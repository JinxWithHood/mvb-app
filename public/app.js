document.addEventListener('DOMContentLoaded', () => {
    // Platzhalter "Live-Verlauf & Position": Flexity und NGT8D fahren abwechselnd durch
    (function alternatePlaceholderTram() {
        const img = document.querySelector('.placeholder-tram-img');
        if (!img) return;
        const trams = [
            { src: 'assets/tram_mvb.webp', alt: 'MVB Flexity Niederflurbahn' },
            { src: 'assets/tram_ngt8d_v2.webp', alt: 'MVB NGT8D Niederflurbahn' },
        ];
        new Image().src = trams[1].src;          // preload, so the swap never flickers
        let i = 0;
        // the swap happens between two passes, when the tram is outside the visible rail
        img.addEventListener('animationiteration', () => {
            i = (i + 1) % trams.length;
            img.src = trams[i].src;
            img.alt = trams[i].alt;
            img.classList.toggle('is-ngt8d', i === 1);
        });
    })();

    // -----------------------------------------------------------------------
    // Constants & Configuration
    // -----------------------------------------------------------------------
    const isLocalEnv = (
        window.location.protocol === 'file:' ||
        window.location.hostname === 'localhost' ||
        window.location.hostname === '127.0.0.1' ||
        window.location.hostname.startsWith('192.168.') ||
        window.location.hostname.startsWith('10.') ||
        window.location.hostname === ''
    );

    // Support Render static deployment fallback or custom backend URL
    const customApiUrl = localStorage.getItem('custom_api_url') || new URLSearchParams(window.location.search).get('api');
    if (customApiUrl) {
        localStorage.setItem('custom_api_url', customApiUrl);
    }
    
    let API_BASE = customApiUrl;
    if (!API_BASE) {
        if (isLocalEnv) {
            API_BASE = 'http://127.0.0.1:5000/api';
        } else if (window.location.hostname.includes('magdeburg-mobil.onrender.com')) {
            // magdeburg-mobil is a static frontend deployment, route API to active Python backend
            API_BASE = 'https://mvb-app.onrender.com/api';
        } else {
            API_BASE = '/api';
        }
    }

    // Home Screen Cards behavior & Navigation Logo Link
    const homeCards = document.querySelectorAll('.home-card');
    homeCards.forEach(card => {
        card.addEventListener('click', () => {
            const target = card.getAttribute('data-target');
            switchTab(target);
            if (target === 'departures') {
                setPlanView('board');
                fetchDepartures();
                scrollToResults();
            } else if (target === 'connections') {
                setTimeout(() => {
                    const di = document.getElementById('destInput');
                    if (di) di.focus();
                }, 100);
            }
        });
    });

    homeCards.forEach(card => {
        card.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                card.click();
            }
        });
    });

    document.querySelectorAll('[data-go]').forEach(el => {
        el.addEventListener('click', () => {
            switchTab(el.getAttribute('data-go'));
            window.scrollTo({ top: 0, behavior: 'smooth' });
        });
    });

    const headerLogo = document.querySelector('.header-logo');
    if (headerLogo) {
        headerLogo.addEventListener('click', () => {
            switchTab('home');
            window.scrollTo({ top: 0, behavior: 'smooth' });
        });
        headerLogo.style.cursor = 'pointer';
    }

    const JS_LINE_COLORS = {
        '1':  '#B22052',
        '2':  '#5566A4',
        '3':  '#F5D300',
        '4':  '#7FC600',
        '5':  '#BA832C',
        '6':  '#6E3B90',
        '8':  '#F0A500',
        '9':  '#006651',
        '10': '#2796B6',
        '13': '#3A4136',
        // SEV lines (MVB Schienenersatzverkehr)
        '40': '#FF6F00',
        '41': '#B22052',
        '42': '#5566A4',
        '43': '#F5D300',
        '44': '#7FC600',
        '45': '#BA832C',
        '46': '#6E3B90',
        '47': '#E70097',
        '48': '#F0A500',
        '49': '#006651',
        // Bus lines
        '51': '#5566A4',
        '52': '#F0A500',
        '53': '#F5D300',
        '54': '#7FC600',
        '55': '#BA832C',
        '56': '#E1C700',
        '57': '#E70097',
        '58': '#008B8B',
        '59': '#006651',
        '61': '#2796B6',
        '66': '#B13507',
        '69': '#6E3B90',
        '71': '#CC1F2F',
        '72': '#006EB7',
        '73': '#3A4136',
        // S-Bahn
        'S1': '#00975F',
        'S':  '#00975F',
        // HSB
        'HSB': '#8B0000',
        'KVG9': '#ADB9A6',
        'N1': '#B22052',
        'N2': '#6E3B90',
        'N3': '#CC1F2F',
        'N4': '#007757',
        'N5': '#F5D300',
        'N6': '#F0A500',
        'N7': '#2796B6',
        'N8': '#C7066E',
        'N9': '#E73F0C',
    };



    // -----------------------------------------------------------------------
    // State Management
    // -----------------------------------------------------------------------
    let currentStation = { id: '7393', name: 'Magdeburg, Hauptbahnhof/Willy-Brandt-Platz' };
    let currentPlanView = (() => {
        try { return localStorage.getItem('mvb_plan_mode') === 'routes' ? 'routes' : 'board'; } catch (e) { return 'board'; }
    })();
    
    let activeFilters = {
        all: true,
        tram: false,
        bus: false,
        sbahn: false,
        regional: false
    };

    let departuresCache = [];
    let isNowModeActive = true;
    let nowInterval = null;
    let silentFetchInterval = null;
    let connectionStopsInterval = null;
    let activeJourneyData = null;
    let journeyDetailInterval = null;
    let alertsInterval = null;
    let clockInterval = null;

    // PWA Service Worker Registration
    if ('serviceWorker' in navigator) {
        navigator.serviceWorker.register('/sw.js')
            .then(() => console.log('Service Worker registriert'))
            .catch(err => console.error('Service Worker Fehler:', err));
    }

    // -----------------------------------------------------------------------
    // DOM Elements
    // -----------------------------------------------------------------------
    const appContainer = document.getElementById('app');

    // Header
    const headerTime = document.getElementById('headerTime');
    const headerNavLinks = document.querySelectorAll('.header-nav .nav-link');
    const headerAlertBadge = document.getElementById('headerAlertBadge');
    const themeToggleBtn = document.getElementById('themeToggleBtn');

    // Bottom Navigation (Mobile)
    const tabButtonsMobile = document.querySelectorAll('.tab-nav-mobile .tab-btn');
    const alertBadgeMobile = document.getElementById('alertBadge');

    // Hero section and forms
    const heroSection = document.getElementById('heroSection');
    const formDepartures = document.getElementById('form-departures');

    // Departures Form
    const stationInput = document.getElementById('stationInput');
    const stationSuggestions = document.getElementById('stationSuggestions');
    const clearStationBtn = document.getElementById('clearStation');
    const depDate = document.getElementById('depDate');
    const depTime = document.getElementById('depTime');
    const depDuration = document.getElementById('depDuration');
    const nowBtn = document.getElementById('nowBtn');
    const submitDepBtn = document.getElementById('submitDepBtn');

    const swapBtn = document.getElementById('swapBtn');
    const destInput = document.getElementById('destInput');

    // Quick Action Bar
    const actionButtons = document.querySelectorAll('.quick-action-bar .action-btn');

    // Timetable Results layout
    const mainResultsArea = document.getElementById('main-results-area');
    const tabPanels = document.querySelectorAll('.result-tab-content');

    // Departures Result List
    const filterPills = document.querySelectorAll('.filter-pill');
    const departuresList = document.getElementById('departuresList');
    const departuresLoading = document.getElementById('departuresLoading');
    const departuresEmpty = document.getElementById('departuresEmpty');


    // Alerts & Traffic Hub Result List
    const alertsList = document.getElementById('alertsList');
    const alertsLoading = document.getElementById('alertsLoading');
    const alertsStatusTitle = document.getElementById('alertsStatusTitle');
    const alertsStatusSubtitle = document.getElementById('alertsStatusSubtitle');
    const statusIndicatorDot = document.getElementById('statusIndicatorDot');
    const refreshAlertsBtn = document.getElementById('refreshAlertsBtn');
    const alertsPushCard = document.getElementById('alertsPushCard');
    const pushStatusIcon = document.getElementById('pushStatusIcon');
    const pushStatusHeadline = document.getElementById('pushStatusHeadline');
    const pushStatusSubline = document.getElementById('pushStatusSubline');
    const togglePushBtn = document.getElementById('togglePushBtn');
    const testPushBtn = document.getElementById('testPushBtn');
    const alertsSearchInput = document.getElementById('alertsSearchInput');
    const clearAlertsSearch = document.getElementById('clearAlertsSearch');
    const alertChipBtns = document.querySelectorAll('.alert-chip-btn');
    const countAll = document.getElementById('countAll');
    const countTram = document.getElementById('countTram');
    const countBus = document.getElementById('countBus');
    const countCritical = document.getElementById('countCritical');



    // Desktop Details Panel
    const detailsPlaceholder = document.getElementById('detailsPlaceholder');
    const detailsContent = document.getElementById('detailsContent');
    const detailsLineBadge = document.getElementById('detailsLineBadge');
    const detailsTitle = document.getElementById('detailsTitle');
    const detailsSubtitle = document.getElementById('detailsSubtitle');
    const detailsMessages = document.getElementById('detailsMessages');
    const detailsRoute = document.getElementById('detailsRoute');
    const detailsOperator = document.getElementById('detailsOperator');

    // Mobile Journey Modal
    const journeyModal = document.getElementById('journeyModal');
    const journeyModalTitle = document.getElementById('journeyModalTitle');
    const modalLineBadge = document.getElementById('modalLineBadge');
    const modalDirection = document.getElementById('modalDirection');
    const journeyMessages = document.getElementById('journeyMessages');
    const journeyRoute = document.getElementById('journeyRoute');
    const journeyLoading = document.getElementById('journeyLoading');
    const modalOperator = document.getElementById('modalOperator');
    const closeModalBtn = document.getElementById('closeModal');

    // Loading screen state
    let isInitialLoad = true;
    let loadingStatusInterval = null;

    // Close desktop details button wiring
    const detailsCloseBtn = document.getElementById('detailsCloseBtn');
    if (detailsCloseBtn) {
        detailsCloseBtn.addEventListener('click', () => {
            if (journeyDetailInterval) {
                clearInterval(journeyDetailInterval);
                journeyDetailInterval = null;
            }
            activeJourneyData = null;
            detailsContent.style.display = 'none';
            detailsPlaceholder.style.display = 'flex';
        });
    }

    // Clock Widgets
    const widgetClockTime = document.getElementById('widgetClockTime');
    const widgetClockDate = document.getElementById('widgetClockDate');

    // -----------------------------------------------------------------------
    // Theming Engine & Secret Jinx Mode System
    // -----------------------------------------------------------------------
    let currentTheme = localStorage.getItem('theme') || 'light';
    let isJinxUnlocked = localStorage.getItem('jinx_unlocked') === 'true' || currentTheme === 'jinx';
    let themeClickCount = 0;
    let themeClickTimer = null;
    let jinxCanvas = null;
    let jinxAnimId = null;

    let jinxResizeBound = false;
    const jinxSpriteCache = {};
    function jinxGlowSprite(color) {
        if (jinxSpriteCache[color]) return jinxSpriteCache[color];
        const c = document.createElement('canvas');
        c.width = c.height = 32;
        const g = c.getContext('2d');
        const grd = g.createRadialGradient(16, 16, 0, 16, 16, 16);
        grd.addColorStop(0, '#ffffff');
        grd.addColorStop(0.2, color);
        grd.addColorStop(1, 'rgba(0,0,0,0)');
        g.fillStyle = grd;
        g.fillRect(0, 0, 32, 32);
        return (jinxSpriteCache[color] = c);
    }

    function initJinxParticleCanvas() {
        if (!jinxCanvas) {
            jinxCanvas = document.createElement('canvas');
            jinxCanvas.className = 'jinx-sparks-canvas';
            document.body.appendChild(jinxCanvas);
        }

        jinxCanvas.style.display = 'block';
        const ctx = jinxCanvas.getContext('2d');
        let width = jinxCanvas.width = window.innerWidth;
        let height = jinxCanvas.height = window.innerHeight;

        if (!jinxResizeBound) {
            jinxResizeBound = true;
            window.addEventListener('resize', () => {
                if (jinxCanvas) {
                    jinxCanvas.width = window.innerWidth;
                    jinxCanvas.height = window.innerHeight;
                }
            });
        }

        const particles = [];
        const colors = ['#FF007F', '#FF0055', '#00F0FF', '#E0AAFF', '#FF3399', '#9900FF'];
        const count = window.innerWidth < 700 ? 28 : 45;
        for (let i = 0; i < count; i++) {
            const color = colors[Math.floor(Math.random() * colors.length)];
            particles.push({
                x: Math.random() * width,
                y: Math.random() * height,
                radius: Math.random() * 2.8 + 1,
                sprite: jinxGlowSprite(color),
                speedY: -(Math.random() * 1.6 + 0.6),
                speedX: (Math.random() - 0.5) * 0.9,
                alpha: Math.random() * 0.8 + 0.2
            });
        }

        function drawParticles() {
            if (currentTheme !== 'jinx') {
                if (jinxCanvas) jinxCanvas.style.display = 'none';
                jinxAnimId = null;
                return;
            }
            width = jinxCanvas.width;
            height = jinxCanvas.height;
            ctx.clearRect(0, 0, width, height);
            if (!document.hidden) {
                for (const p of particles) {
                    p.y += p.speedY;
                    p.x += p.speedX;
                    if (p.y < -10) {
                        p.y = height + 10;
                        p.x = Math.random() * width;
                    }
                    const s = p.radius * 5;
                    ctx.globalAlpha = p.alpha;
                    ctx.drawImage(p.sprite, p.x - s / 2, p.y - s / 2, s, s);
                }
                ctx.globalAlpha = 1;
            }
            jinxAnimId = requestAnimationFrame(drawParticles);
        }

        if (jinxAnimId) cancelAnimationFrame(jinxAnimId);
        drawParticles();
    }

    const THEME_META_COLORS = { light: '#018e4a', dark: '#041c10', jinx: '#10081e', fif: '#04382f', wings: '#07060c', fcm: '#0a1d4a' };
    const themeIconSvg = (id) => `<svg class="ico" aria-hidden="true"><use href="#${id}"/></svg>`;

    // what you do, for the Nacht-Design (she comments on it) – nothing is sent in other designs
    function mvbAct(type, detail) {
        if (currentTheme !== 'wings') return;
        try { document.dispatchEvent(new CustomEvent('mvb:act', { detail: Object.assign({ type }, detail || {}) })); } catch (e) { /* ignore */ }
    }
    function heroViewNow() {
        const v = appContainer.getAttribute('data-view') || 'home';
        return v === 'departures' && currentPlanView === 'routes' ? 'connections' : v;
    }

    function applyTheme(theme) {
        if (!['light', 'dark', 'jinx', 'fif', 'wings', 'fcm'].includes(theme)) theme = 'light';
        currentTheme = theme;
        appContainer.classList.remove('theme-light', 'theme-dark', 'theme-jinx', 'theme-fif', 'theme-wings', 'theme-fcm');
        appContainer.classList.add(`theme-${theme}`);
        const onDark = theme === 'fif' || theme === 'wings' || theme === 'fcm';
        if (onDark) appContainer.classList.add('theme-dark');   // the secret themes build on the dark theme
        wingsFeathers(theme === 'wings');
        setFavicon(theme === 'wings' ? 'assets/wings-icon.svg' : null);
        wingsNight();
        wingsBlink();
        tellSkin(theme);
        document.body.setAttribute('data-theme', theme);
        document.dispatchEvent(new CustomEvent('mvb:theme', { detail: theme }));
        try { updateHeroTexts(heroViewNow()); } catch (e) { /* first call: not ready yet */ }

        if (theme === 'light') {
            if (themeToggleBtn) themeToggleBtn.innerHTML = themeIconSvg('i-moon');
            if (jinxCanvas) jinxCanvas.style.display = 'none';
        } else if (theme === 'dark') {
            if (themeToggleBtn) themeToggleBtn.innerHTML = themeIconSvg('i-sun');
            if (jinxCanvas) jinxCanvas.style.display = 'none';
        } else if (theme === 'jinx') {
            if (themeToggleBtn) themeToggleBtn.textContent = '💣';
            initJinxParticleCanvas();
        } else if (onDark) {
            if (themeToggleBtn) themeToggleBtn.textContent = { fif: '🚋', wings: '🖤', fcm: '⚽' }[theme];
            if (jinxCanvas) jinxCanvas.style.display = 'none';
        }

        if (window.LiveMap) window.LiveMap.setTheme(theme === 'wings' ? 'wings' : (onDark ? 'dark' : theme));

        const metaTheme = document.querySelector('meta[name="theme-color"]');
        if (metaTheme) metaTheme.setAttribute('content', THEME_META_COLORS[theme]);
        try { localStorage.setItem('theme', theme); } catch (e) {}
    }

    // ---- Wings: falling feathers while the theme is on ----
    let featherBox = null;
    const FEATHER_SVG = '<svg viewBox="0 0 24 60" aria-hidden="true"><path d="M12 58c0-14 1-30 2-44C15 8 19 3 22 2c-1 6-1 12-3 18-2 7-5 13-7 20 1-8 0-15-2-21C8 13 5 8 3 4c3 1 6 5 8 10" fill="currentColor"/><path d="M12 58V12" stroke="rgba(255,255,255,.25)" stroke-width=".8" fill="none"/></svg>';
    // own tab icon for the Wings skin (back to the normal one for all other themes)
    function setFavicon(href) {
        document.querySelectorAll('link[rel="icon"]').forEach((l) => {
            if (!l.dataset.orig) { l.dataset.orig = l.getAttribute('href'); l.dataset.origType = l.getAttribute('type') || ''; }
            const want = href || l.dataset.orig;
            if (l.getAttribute('href') === want) return;
            const n = l.cloneNode();                       // a new element makes browsers really swap the icon
            n.setAttribute('href', want);
            n.setAttribute('type', href ? 'image/svg+xml' : l.dataset.origType);
            l.replaceWith(n);
        });
    }

    // ---- Wings: the girl in the picture blinks now and then (patch with closed eyes over the backdrop) ----
    // the button next to the skin button switches blinking off (also the eyes in the header at night)
    const blinkBtn = document.getElementById('blinkToggleBtn');
    let blinkEl = null, blinkTimer = null;
    const blinkAllowed = () => { try { return localStorage.getItem('wings_blink') !== 'off'; } catch (e) { return true; } };
    // the closed-eyes picture has the same size as the backdrop and uses the same CSS sizing
    // (cover, centre top) → it lines up exactly, whatever the screen, zoom or scrollbar
    function blinkOnce(double) {
        if (!blinkEl) return;
        blinkEl.classList.add('shut');
        setTimeout(() => {
            if (!blinkEl) return;
            blinkEl.classList.remove('shut');
            if (double) setTimeout(() => blinkOnce(false), 230);
        }, 150);
    }
    function scheduleBlink() {
        clearTimeout(blinkTimer);
        blinkTimer = setTimeout(() => {
            if (!document.hidden) blinkOnce(Math.random() < 0.2);
            scheduleBlink();
        }, 3500 + Math.random() * 5500);
    }
    function wingsBlink() {
        const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
        const isWings = currentTheme === 'wings';
        if (blinkBtn) {
            blinkBtn.hidden = !isWings;
            const on = blinkAllowed();
            blinkBtn.setAttribute('aria-pressed', String(on));
            blinkBtn.classList.toggle('off', !on);
            blinkBtn.title = on ? 'Blinzeln aus' : 'Blinzeln an';
            blinkBtn.setAttribute('aria-label', blinkBtn.title);
        }
        appContainer.classList.toggle('wings-noblink', isWings && !blinkAllowed());
        const want = isWings && blinkAllowed() && !reduced;
        if (want && !blinkEl) {
            blinkEl = document.createElement('div');
            blinkEl.className = 'wings-blink';
            blinkEl.setAttribute('aria-hidden', 'true');
            appContainer.insertBefore(blinkEl, appContainer.firstChild);
            scheduleBlink();
        } else if (!want && blinkEl) {
            clearTimeout(blinkTimer);
            blinkEl.remove();
            blinkEl = null;
        }
    }
    if (blinkBtn) blinkBtn.addEventListener('click', () => {
        const on = !blinkAllowed();
        try { localStorage.setItem('wings_blink', on ? 'on' : 'off'); } catch (e) {}
        wingsBlink();
        showToast(on ? '👁 Blinzeln an' : '👁 Blinzeln aus', 'success');
    });

    // ---- Wings: new disruptions are announced by the girl herself (instead of the plain toast) ----
    const WINGS_LINES = {
        morning: ['Guten Morgen … leider mit Planänderung.', 'Kaffee hast du? Gut. Du wirst ihn brauchen.', 'Frühaufsteher, hm? Dann weißt du es als Erste(r).', 'Noch müde? Die Bahn auch, scheint\'s.'],
        day: ['Psst … da ist was passiert.', 'Hab da was für dich …', 'Na sowas – eine neue Störung.', 'Kleine Planänderung für dich.', 'Ich hab für dich hingeschaut.', 'Lies das besser, bevor du losgehst.'],
        evening: ['Feierabend? Nicht ganz so schnell …', 'Bevor du heimfährst – schau mal.', 'Die Stadt wird ruhig. Die Störungen nicht.', 'Ich halt dir den Rücken frei. Hier:'],
        night: ['Die Nacht ist lang … und das hier kam gerade rein.', 'Noch wach? Dann solltest du das wissen.', 'Im Dunkeln sehe ich alles. Auch das hier.', 'Pssst. Nicht erschrecken.', 'Die letzte Bahn wartet nicht auf dich – lies schnell.'],
        critical: ['Oh oh … das wird ungemütlich.', 'Achtung – das ist ernst.', 'Das gefällt mir gar nicht …', 'Plan B, jetzt sofort.', 'Halt dich fest.'],
        cancel: ['Die fällt aus. Ich bring dich trotzdem nach Hause.', 'Ausfall. Wir finden einen anderen Weg.', 'Die kommt nicht. Aber ich bin ja da.'],
        detour: ['Umweg gefällig? Hast du jetzt eh.', 'Die nehmen heute die scenic route.', 'Andere Strecke, gleiches Ziel.'],
        construction: ['Baustelle. Mal wieder.', 'Die bauen. Du fährst drumherum.'],
        accident: ['Da ist was passiert … pass auf dich auf.', 'Ein Unfall. Bitte vorsichtig heute.'],
    };
    function wingsLine(alert) {
        const t = `${alert.title || ''} ${alert.desc || alert.description || ''}`.toLowerCase();
        const h = new Date().getHours();
        const pools = [];
        if (alert.critical) pools.push('critical');
        if (/ausfall|fällt aus|fallen aus|entfällt|entfallen/.test(t)) pools.push('cancel');
        if (/verkehrsunfall|\bunfalls?\b|kollision/.test(t) && !/technik|technisch/.test(t)) pools.push('accident');
        if (/umleit|umgeleitet/.test(t)) pools.push('detour');
        if (/bauarbeit|baustelle|gleisbau/.test(t)) pools.push('construction');
        pools.push(h >= 22 || h < 5 ? 'night' : h < 10 ? 'morning' : h < 17 ? 'day' : 'evening');
        // mostly the most fitting pool, sometimes the time of day – so it doesn't get old
        const pick = Math.random() < 0.7 ? pools[0] : pools[pools.length - 1];
        const pool = WINGS_LINES[pick];
        let last = '';
        try { last = sessionStorage.getItem('wings_last_line') || ''; } catch (e) {}
        let said = pool[Math.floor(Math.random() * pool.length)];
        if (said === last && pool.length > 1) said = pool[(pool.indexOf(said) + 1) % pool.length];
        try { sessionStorage.setItem('wings_last_line', said); } catch (e) {}
        return said;
    }
    function wingsAlert(alert, count) {
        if (!alert) return;
        document.querySelectorAll('.wings-alert').forEach((x) => x.remove());
        const crit = !!alert.critical;
        const said = wingsLine(alert);
        const lines = (alert.lines || []).slice(0, 6).map((l) => `<span class="wa-line">${escapeHtml(String(l).replace(/^Linie\s*/i, ''))}</span>`).join('');
        const more = count > 1 ? `<small class="wa-more">+ ${count - 1} weitere</small>` : '';
        const box = document.createElement('div');
        box.className = 'wings-alert' + (crit ? ' crit' : '');
        box.setAttribute('role', 'alert');
        box.innerHTML = `
            <div class="wa-girl" aria-hidden="true"></div>
            <div class="wa-bubble">
              <button type="button" class="wa-x" aria-label="Schließen">×</button>
              <p class="wa-said">${escapeHtml(said)}</p>
              <strong class="wa-title">${escapeHtml(alert.title || 'Neue Störung')}</strong>
              ${lines ? `<div class="wa-lines">${lines}</div>` : ''}
              <div class="wa-foot">${more}<button type="button" class="wa-go">Ansehen</button></div>
            </div>`;
        document.body.appendChild(box);
        if ('vibrate' in navigator) { try { navigator.vibrate(crit ? [60, 40, 60, 40, 200] : [40, 60, 120]); } catch (e) {} }
        requestAnimationFrame(() => requestAnimationFrame(() => box.classList.add('on')));
        let t = null;
        const close = () => { clearTimeout(t); box.classList.remove('on'); box.classList.add('off'); setTimeout(() => box.remove(), 600); };
        t = setTimeout(close, crit ? 20000 : 13000);
        box.addEventListener('mouseenter', () => clearTimeout(t));
        box.querySelector('.wa-x').addEventListener('click', close);
        box.querySelector('.wa-go').addEventListener('click', () => { close(); switchTab('alerts'); });
    }
    window.MVBWingsAlert = { show: (a, n) => wingsAlert(a || { title: 'Linie 9: Umleitung wegen Bauarbeiten', lines: ['Linie 9', 'Linie N9'] }, n || 1) };

    // tell the service worker which skin is on (push notifications get the Wings look)
    function tellSkin(theme) {
        try {
            const msg = { type: 'skin', skin: theme };
            if (navigator.serviceWorker && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage(msg);
            else if (navigator.serviceWorker) navigator.serviceWorker.ready.then((r) => r.active && r.active.postMessage(msg)).catch(() => {});
        } catch (e) { /* ignore */ }
        if (window.MVBPush && window.MVBPush.setSkin) window.MVBPush.setSkin(theme);
    }

    // at night (22–5 Uhr) the Wings skin gets more intense: more fog, more feathers, eyes in the header
    let nightTimer = null, nightOn = null;
    function isNight() { const h = new Date().getHours(); return h >= 21 || h < 5; }

    // Wings: the background follows the time of day – darker minute by minute in the evening, deepest
    // ("she stays in the shadow") from midnight to 5, then dawn with a short warm glimmer. No jumps.
    const DUSK = [[0, 1], [300, 1], [420, 0], [1020, 0], [1260, 0.5], [1440, 1]];   // [minute of day, darkness]
    function duskLevel(min) {
        for (let i = 1; i < DUSK.length; i++) {
            const [m1, d1] = DUSK[i], [m0, d0] = DUSK[i - 1];
            if (min <= m1) { const t = (min - m0) / (m1 - m0); return d0 + (d1 - d0) * (t * t * (3 - 2 * t)); }
        }
        return 1;
    }
    function wingsDusk() {
        let layer = document.getElementById('wingsDusk');
        if (currentTheme !== 'wings') {
            if (layer) layer.remove();
            appContainer.classList.remove('wings-deep');
            appContainer.style.removeProperty('--wd');
            return;
        }
        const now = new Date();
        const forced = parseFloat(localStorage.getItem('wings_dusk_test'));      // for testing: 0…1
        const min = now.getHours() * 60 + now.getMinutes() + now.getSeconds() / 60;
        const d = Number.isFinite(forced) ? Math.max(0, Math.min(1, forced)) : duskLevel(min);
        const dawn = Number.isFinite(forced) ? 0 : (min > 300 && min < 450 ? Math.sin(Math.PI * (min - 300) / 150) : 0);   // 5:00–7:30
        if (!layer) {
            layer = document.createElement('div');
            layer.id = 'wingsDusk';
            layer.className = 'wings-dusk';
            layer.setAttribute('aria-hidden', 'true');
            layer.innerHTML = '<i class="wd-shade"></i><i class="wd-dawn"></i><i class="wd-eyes"></i>';
            appContainer.insertBefore(layer, appContainer.firstChild);
        }
        // where her face is: the picture is drawn "center top / cover" (1376 × 768)
        const w = window.innerWidth, h = window.innerHeight, sc = Math.max(w / 1376, h / 768);
        const ox = (w - 1376 * sc) / 2;
        const st = appContainer.style;
        st.setProperty('--wd', d.toFixed(3));
        st.setProperty('--wdawn', dawn.toFixed(3));
        st.setProperty('--wfx', `${Math.round(ox + 693 * sc)}px`);
        st.setProperty('--wfy', `${Math.round(352 * sc)}px`);
        st.setProperty('--we1x', `${Math.round(ox + 646 * sc)}px`);
        st.setProperty('--we2x', `${Math.round(ox + 741 * sc)}px`);
        st.setProperty('--wey', `${Math.round(342 * sc)}px`);
        st.setProperty('--wes', `${Math.max(10, Math.round(26 * sc))}px`);
        appContainer.classList.toggle('wings-deep', d >= 0.75);
    }
    window.addEventListener('resize', () => { if (currentTheme === 'wings') wingsDusk(); }, { passive: true });

    function wingsNight() {
        wingsDusk();
        const on = currentTheme === 'wings' && (isNight() || localStorage.getItem('wings_night') === 'force');
        if (on !== nightOn) {
            nightOn = on;
            appContainer.classList.toggle('wings-night', on);
            let fog = document.getElementById('wingsFog');
            if (on && !fog) {
                fog = document.createElement('div');
                fog.id = 'wingsFog';
                fog.className = 'wings-fog';
                fog.setAttribute('aria-hidden', 'true');
                fog.innerHTML = '<i></i><i></i><i></i>';
                appContainer.insertBefore(fog, appContainer.firstChild);
            } else if (!on && fog) fog.remove();
            let eyes = document.getElementById('wingsEyes');
            const header = document.querySelector('.app-header');
            if (on && !eyes && header) {
                eyes = document.createElement('span');
                eyes.id = 'wingsEyes';
                eyes.className = 'wings-eyes';
                eyes.setAttribute('aria-hidden', 'true');
                eyes.innerHTML = '<i></i><i></i>';
                eyes.style.animationDelay = `${-Math.round(Math.random() * 20)}s`;
                header.appendChild(eyes);
            } else if (!on && eyes) eyes.remove();
            if (featherBox) { featherBox.remove(); featherBox = null; }
            wingsFeathers(currentTheme === 'wings');
        }
        clearTimeout(nightTimer);
        if (currentTheme === 'wings') nightTimer = setTimeout(wingsNight, 60000);
    }

    function wingsFeathers(on) {
        const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!on || reduced) { if (featherBox) { featherBox.remove(); featherBox = null; } return; }
        if (featherBox) return;
        featherBox = document.createElement('div');
        featherBox.className = 'wings-feathers';
        featherBox.setAttribute('aria-hidden', 'true');
        const count = appContainer.classList.contains('wings-night') ? 18 : 9;
        for (let i = 0; i < count; i++) {
            const f = document.createElement('span');
            f.className = 'wf';
            f.innerHTML = FEATHER_SVG;
            f.style.left = `${Math.round(Math.random() * 100)}%`;
            f.style.animationDuration = `${14 + Math.random() * 12}s`;
            f.style.animationDelay = `${-Math.random() * 20}s`;
            f.style.setProperty('--s', (0.6 + Math.random() * 0.8).toFixed(2));
            f.style.setProperty('--sway', `${Math.round(30 + Math.random() * 60)}px`);
            featherBox.appendChild(f);
        }
        document.body.appendChild(featherBox);
    }

    // ---- Wings intro: darkness & fog → violet eyes open → lightning, the wings spread
    //      (the picture opens from the centre) with a feather storm → title → fades into the theme ----
    function triggerWings() {
        if (document.querySelector('.wings-reveal')) return;
        try { localStorage.setItem('wings_unlocked', 'true'); } catch (e) {}
        const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
        // the picture is placed exactly like the theme background (cover, centre top) → seamless hand-over
        const IW = 1376, IH = 768, vw = window.innerWidth, vh = window.innerHeight;
        const sc = Math.max(vw / IW, vh / IH), x0 = (vw - IW * sc) / 2;
        const eye = (x, y) => `left:${(x0 + x * sc).toFixed(0)}px;top:${(y * sc).toFixed(0)}px`;
        const cx = x0 + 692 * sc, cy = 360 * sc;                 // between the eyes – the wings open from here
        // wing-shaped opening: the same 8-point outline, tiny → far beyond the screen
        const WING = [[0, -0.3], [1.15, -0.95], [1.45, 0.05], [0.95, 0.9], [0, 0.55], [-0.95, 0.9], [-1.45, 0.05], [-1.15, -0.95]];
        const poly = (k) => `polygon(${WING.map(([x, y]) => `${(cx + x * k).toFixed(1)}px ${(cy + y * k).toFixed(1)}px`).join(',')})`;
        const big = Math.max(vw, vh) * 2.2;
        let feathers = '';
        for (let i = 0; i < 46; i++) {
            const side = i % 2 ? 1 : -1;
            const a = (side > 0 ? 0 : Math.PI) + (Math.random() - 0.5) * 1.6;
            const d = 0.35 + Math.random() * 0.75;
            const near = Math.random() < 0.3;
            feathers += `<span class="wf2${near ? ' near' : ''}" style="--x:${(Math.cos(a) * d * vw).toFixed(0)}px;--y:${(Math.sin(a) * d * vh * 0.6 + vh * 0.35).toFixed(0)}px;`
                + `--r:${Math.round(Math.random() * 900 - 450)}deg;--d:${(Math.random() * 0.5).toFixed(2)}s;--s:${(near ? 1.6 + Math.random() : 0.6 + Math.random() * 0.7).toFixed(2)};`
                + `left:${cx.toFixed(0)}px;top:${cy.toFixed(0)}px">${FEATHER_SVG}</span>`;
        }
        const title = 'Die Nacht gehört dir'.split('').map((c, i) => (c === ' ' ? ' ' : `<span style="--i:${i}">${c}</span>`)).join('');
        const reveal = document.createElement('div');
        reveal.className = 'wings-reveal';
        reveal.setAttribute('role', 'dialog');
        reveal.setAttribute('aria-label', 'Neues Design');
        reveal.innerHTML = `
            <div class="wr-fog a"></div><div class="wr-fog b"></div>
            <div class="wr-img" style="--cx:${cx.toFixed(0)}px;--cy:${cy.toFixed(0)}px;--p0:${poly(0.01)};--p1:${poly(big)};background-size:${(IW * sc).toFixed(0)}px auto;background-position:${x0.toFixed(0)}px 0"></div>
            <i class="wr-eye" style="${eye(645, 342)}"></i><i class="wr-eye" style="${eye(740, 342)}"></i>
            <div class="wr-flash"></div>
            <div class="wr-feathers">${feathers}</div>
            <div class="wr-title"><b>${title}</b></div>
            <div class="wr-skip">Antippen zum Überspringen</div>`;
        document.body.appendChild(reveal);
        const timers = [];
        const at = (ms, fn) => timers.push(setTimeout(fn, reduced ? Math.min(ms, 300) : ms));
        let done = false;
        const finish = () => {
            if (done) return;
            done = true;
            timers.forEach(clearTimeout);
            applyTheme('wings');
            reveal.classList.add('st-eyes', 'st-open', 'st-title', 'out');
            setTimeout(() => reveal.remove(), 1300);
            showToast('🖤 Neues Design aktiviert 🖤', 'success');
        };
        requestAnimationFrame(() => requestAnimationFrame(() => reveal.classList.add('on')));
        at(500, () => reveal.classList.add('st-eyes'));                       // the eyes light up in the dark
        at(1900, () => {                                                       // lightning, the wings spread
            reveal.classList.add('st-open');
            if ('vibrate' in navigator) { try { navigator.vibrate([30, 30, 160]); } catch (e) {} }
        });
        at(2300, () => applyTheme('wings'));                                   // already there behind the picture
        at(2900, () => reveal.classList.add('st-title'));
        at(6200, finish);
        reveal.addEventListener('click', finish);
    }

    function triggerJinxExplosion() {
        if (!isJinxUnlocked) {
            isJinxUnlocked = true;
            localStorage.setItem('jinx_unlocked', 'true');
        }

        // New escalating glitch → countdown → BOOM sequence (jinx-fx.js)
        if (window.JinxFX && typeof window.JinxFX.play === 'function') {
            if (window.JinxFX.isRunning && window.JinxFX.isRunning()) return;
            window.JinxFX.play({
                app: appContainer,
                onBoom: () => applyTheme('jinx'),
                onDone: () => showToast('💣💥 BOOM! Jinx Secret aktiviert! 💥💣', 'success')
            });
            return;
        }

        // Fallback: classic one-shot explosion
        // 1. Screenshake on entire app container
        appContainer.classList.remove('jinx-screenshake');
        void appContainer.offsetWidth; // trigger reflow
        appContainer.classList.add('jinx-screenshake');
        setTimeout(() => appContainer.classList.remove('jinx-screenshake'), 750);

        // 2. Mobile Haptic Vibration
        if ('vibrate' in navigator) {
            try {
                navigator.vibrate([100, 50, 200, 50, 300]);
            } catch (e) {}
        }

        // 3. Shockwave & Glitch Explosion Overlay
        const explosion = document.createElement('div');
        explosion.className = 'jinx-explosion-overlay';
        explosion.innerHTML = `
            <div class="jinx-shockwave-ring"></div>
            <div class="jinx-explosion-burst">💣💥</div>
        `;
        document.body.appendChild(explosion);
        setTimeout(() => explosion.remove(), 850);

        // 4. Flash Screen Overlay
        const flash = document.createElement('div');
        flash.className = 'jinx-flash-overlay';
        document.body.appendChild(flash);
        setTimeout(() => flash.remove(), 600);

        // 5. Apply Jinx Theme
        applyTheme('jinx');
        showToast('💣💥 BOOM! Jinx Secret aktiviert! 💥💣', 'success');
    }

    function triggerJinxUnlock(forceToggle = false) {
        triggerJinxExplosion();
    }

    if (themeToggleBtn) {
        themeToggleBtn.addEventListener('click', () => {
            if (['jinx', 'fif', 'wings', 'fcm'].includes(currentTheme)) {
                applyTheme('dark');
                showToast('Farbschema auf Dark Mode gewechselt', 'success');
            } else {
                const nextTheme = currentTheme === 'dark' ? 'light' : 'dark';
                applyTheme(nextTheme);
                showToast(`Farbschema auf ${nextTheme === 'dark' ? 'Dark Mode' : 'Light Mode'} gewechselt`, 'success');
            }
        });
    }

    // Secret: typed into the search bar (Haltestelle / Ziel). The word is only stored as a SHA-256 hash.
    const JINX_HASH = '0b7776fd79681bba58133b9ddd475863970487efd8bd4069f79ca3be0f79bb43';
    const JINX_LEN = 23;
    const WINGS_HASH = '076d4175e09536d292685a81fe2e73698fc640ad587abb8c0aa1532097cefd80';
    async function sha256Hex(text) {
        if (!window.crypto || !crypto.subtle) return '';
        const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, '0')).join('');
    }
    // Wings is a chain: three words, one after the other, each typed on its own (field emptied in between).
    // Only hashes here. Progress lives in this tab for 3 minutes; any other order starts from scratch.
    const WINGS_STEPS = [
        '55f4d3c59ccc6a112bb81006f83bcbef0b38149dd53505ef8b02b5433e6efbfe',
        '04cc1e6a71880b910933288da10b316d028f3123455fa557202f1e84c93898dd',
        WINGS_HASH,
    ];
    const WINGS_STEP_TTL = 180000;
    function wingsStage() {
        try {
            const v = JSON.parse(sessionStorage.getItem('wings_chain') || 'null');
            return v && Date.now() - v.t < WINGS_STEP_TTL ? v.s : 0;
        } catch (e) { return 0; }
    }
    function setWingsStage(n) {
        try { if (n) sessionStorage.setItem('wings_chain', JSON.stringify({ s: n, t: Date.now() })); else sessionStorage.removeItem('wings_chain'); } catch (e) {}
    }
    // a tiny, nameless sign that a step worked: the field flickers violet, one feather falls past it
    function wingsStepSign(field, n) {
        const box = field.closest('.input-wrapper') || field.parentElement;
        if (!box) return;
        box.classList.remove('wings-step', 'wings-step-2');
        void box.offsetWidth;
        box.classList.add('wings-step');
        if (n === 2) box.classList.add('wings-step-2');
        const f = document.createElement('span');
        f.className = 'wings-step-feather';
        f.setAttribute('aria-hidden', 'true');
        f.innerHTML = FEATHER_SVG;
        box.appendChild(f);
        if ('vibrate' in navigator) { try { navigator.vibrate(n === 2 ? [20, 40, 20] : 20); } catch (e) {} }
        setTimeout(() => { f.remove(); box.classList.remove('wings-step', 'wings-step-2'); }, 1600);
    }
    function clearField(t) {
        t.value = '';
        t.dispatchEvent(new Event('input', { bubbles: true }));
    }
    // umlauts typed either way count the same (ü or ue)
    function cleanSecret(v) {
        return (v || '').normalize('NFC').toLowerCase().replace(/[\s\-_]/g, '')
            .replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss');
    }
    let stepTimer = null;
    document.addEventListener('input', async (e) => {
        const t = e.target;
        if (!t || t.tagName !== 'INPUT' || !t.closest('#unifiedSearchWidget')) return;
        const clean = cleanSecret(t.value);
        clearTimeout(stepTimer);
        if (!clean) return;
        if (clean.length >= JINX_LEN && (await sha256Hex(clean.slice(-JINX_LEN))) === JINX_HASH) {
            clearField(t); t.blur(); triggerJinxExplosion(); return;
        }
        // Nacht-Design only: GEBURTSTAGTT.MM. stores the birthday (after typing stops)
        if (currentTheme === 'wings') {
            const bm = /^geburtstag(\d{1,2})\.(\d{1,2})\.?$/.exec(clean);
            if (bm) {
                stepTimer = setTimeout(() => {
                    const again = /^geburtstag(\d{1,2})\.(\d{1,2})\.?$/.exec(cleanSecret(t.value));
                    if (!again || currentTheme !== 'wings' || !window.MVBWingsTalk) return;
                    clearField(t); t.blur();
                    window.MVBWingsTalk.setBirthday(again[1], again[2]);
                    updateHeroTexts(heroViewNow());
                }, 1100);
                return;
            }
        }
        const stage = wingsStage();
        const hash = await sha256Hex(clean);
        if (stage === 2 && hash === WINGS_STEPS[2]) {                 // third word, after the other two
            setWingsStage(0); clearField(t); t.blur(); triggerWings(); return;
        }
        // first and second word: the whole field, and only once typing has stopped (so a longer word
        // that merely starts the same way doesn't count)
        const next = hash === WINGS_STEPS[0] ? 1 : (hash === WINGS_STEPS[1] && stage === 1 ? 2 : 0);
        if (!next) return;
        stepTimer = setTimeout(async () => {
            const now = cleanSecret(t.value);
            if ((await sha256Hex(now)) !== hash) return;
            setWingsStage(next);
            clearField(t);
            wingsStepSign(t, next);
        }, 900);
    });

    applyTheme(currentTheme);

    // -----------------------------------------------------------------------
    // Helper Functions
    // -----------------------------------------------------------------------
    function escapeHtml(str) {
        if (!str) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    const MVB_OFFICIAL_LINE_COLORS = {
        '1': '#B22052', '2': '#5566A4', '3': '#F5D300', '4': '#7FC600',
        '5': '#BA832C', '6': '#6E3B90', '8': '#F0A500', '9': '#006651',
        '10': '#2796B6', '13': '#3A4136', '15': '#B22052',
        '51': '#5566A4', '52': '#F0A500', '53': '#F5D300', '54': '#7FC600',
        '55': '#BA832C', '56': '#E1C700', '57': '#E70097', '58': '#008B8B',
        '59': '#006651', '61': '#2796B6', '66': '#B13507', '69': '#6E3B90',
        '71': '#CC1F2F', '72': '#006EB7', '73': '#3A4136', 'KVG9': '#ADB9A6',
        'N1': '#B22052', 'N2': '#6E3B90', 'N3': '#CC1F2F', 'N4': '#007757',
        'N5': '#F5D300', 'N6': '#F0A500', 'N7': '#2796B6', 'N8': '#C7066E',
        'N9': '#E73F0C', 'S1': '#008037'
    };

    function makeTransitPillHtml(lineKey) {
        const c = MVB_OFFICIAL_LINE_COLORS[lineKey] || '#5566A4';
        const isLight = ['3', '8', '52', '53', '54', '56', 'KVG9', 'N5', 'N6'].includes(lineKey);
        const textColor = isLight ? '#111827' : '#ffffff';
        const shadow = isLight ? 'none' : '0 1px 2px rgba(0,0,0,0.4)';

        let icon = '🚋';
        let name = `Linie ${lineKey}`;
        if (lineKey.startsWith('N')) {
            icon = '🌙';
            name = `Nachtlinie ${lineKey}`;
        } else if (lineKey === 'S1') {
            icon = '🚆';
            name = 'S1';
        } else if (/^\d+$/.test(lineKey) && parseInt(lineKey, 10) >= 50) {
            icon = '🚌';
            name = `Linie ${lineKey}`;
        }

        return ` <span class="transit-pill" style="background-color:${c}; color:${textColor} !important; text-shadow:${shadow}; padding:2px 8px; border-radius:12px; font-weight:700; font-size:0.88em; display:inline-flex; align-items:center; gap:4px;">${icon} ${name}</span> `;
    }

    function formatTransitText(rawStr) {
        if (!rawStr) return '';
        let text = escapeHtml(rawStr);

        // 1. Spacing fixes for glued words and punctuation
        text = text.replace(/([a-zäöüß])([A-ZÄÖÜ])/g, '$1 $2');
        text = text.replace(/(\.)([A-ZÄÖÜ])/g, '$1 $2');
        text = text.replace(/(\d+)\.([A-Za-zÄÖÜäöü])/g, '$1. $2');
        text = text.replace(/\s+([,.:;])/g, '$1');
        text = text.replace(/\s+/g, ' ').trim();

        // 2. Semantic Emojis without duplicate repetitions
        text = text.replace(/\b(Haltestelle|Haltestellen)\b/g, '🚏 $1');
        text = text.replace(/\b(Hauptbahnhof)\b/g, '🚉 $1');
        text = text.replace(/\b(Elbauenpark)\b/g, '🌳 $1');
        text = text.replace(/\b(Arenen|AVNET-Arena|MDCC-Arena|Getec-Arena)\b/g, '🏟️ $1');
        text = text.replace(/\b(Fußballspiel\s+(?:1\.\s*FC\s+Magdeburg|FCM)|Fußballspiel|1\.\s*FC\s+Magdeburg|FCM)\b/g, '⚽ $1');
        text = text.replace(/^(Anreise\b|Hinfahrt\b)/g, '🟢 <strong>$1</strong>');
        text = text.replace(/^(Abreise\b|Rückfahrt\b)/g, '🔴 <strong>$1</strong>');

        // 3. MVB Line Badges with authentic colors
        text = text.replace(/\b(Linien?|Bussen?|Bus|Nachtlinien?|Nachtlinie|Str\.)\s+([0-9NKVG,\sund/–-]+)\b/g, (match, prefix, nums) => {
            const tokens = nums.split(/(\d+|N\d+|KVG\d+|und|,|\s+)/);
            const res = [];
            let pillCount = 0;
            for (const tok of tokens) {
                const t = tok.trim();
                if (MVB_OFFICIAL_LINE_COLORS[t]) {
                    res.push(makeTransitPillHtml(t));
                    pillCount++;
                } else if (t) {
                    res.push(tok);
                }
            }
            // No real line number found (e.g. "Bus und Bahn") -> keep the original text
            if (pillCount === 0) return match;
            return res.join('');
        });

        text = text.replace(/\b(?:S-Bahn\s+)?S1\b/g, makeTransitPillHtml('S1'));

        // 4. Punctuation and spacing cleanup
        text = text.replace(/\s+([,.:;])/g, '$1');
        text = text.replace(/([,.:;])([^\s\d<])/g, '$1 $2');
        text = text.replace(/\.{2,}/g, '.');
        text = text.replace(/\.\s*\./g, '.');
        return text.replace(/\s+/g, ' ').trim();
    }

    function getLuminance(hex) {
        if (!hex) return 0;
        hex = hex.replace('#', '');
        if (hex.length === 3) {
            hex = hex.split('').map(c => c + c).join('');
        }
        const r = parseInt(hex.substr(0, 2), 16);
        const g = parseInt(hex.substr(2, 2), 16);
        const b = parseInt(hex.substr(4, 2), 16);
        return 0.299 * r + 0.587 * g + 0.114 * b;
    }

    function formatPlatform(plat) {
        if (!plat) return '';
        let p = String(plat).trim();
        if (p.toLowerCase().startsWith('gleis')) {
            return p;
        }
        if (p.toLowerCase().startsWith('gl.')) {
            return 'Gleis ' + p.substring(3).trim();
        }
        return 'Gleis ' + p;
    }

    function setDateTimeToNow() {
        const now = new Date();
        const year = now.getFullYear();
        const month = String(now.getMonth() + 1).padStart(2, '0');
        const day = String(now.getDate()).padStart(2, '0');
        const hours = String(now.getHours()).padStart(2, '0');
        const minutes = String(now.getMinutes()).padStart(2, '0');

        const dateStr = `${year}-${month}-${day}`;
        const timeStr = `${hours}:${minutes}`;

        if (isNowModeActive) {
            depDate.value = dateStr;
            depTime.value = timeStr;
        }
    }

    function isDesktopLayout() {
        return window.innerWidth >= 1024;
    }

    window.MVBToast = (m, t) => showToast(m, t);
    // Benachrichtigung: Symbol-Kachel, Titel + Untertitel, optional ein Bild rechts (z. B. 🔔), × und Zeitbalken.
    // showToast('Titel', 'success', { sub: 'Untertitel', art: '🔔', ms: 6000 }) – ohne opts wird ein langer Text
    // an „ – “ / „: “ in Titel und Untertitel geteilt.
    const TOAST_ICONS = {
        success: '<path d="M5 12.5l4.2 4.2L19 7" />',
        info: '<circle cx="12" cy="7.5" r=".6" fill="currentColor"/><path d="M12 11v6"/>',
        warning: '<path d="M12 7v6"/><circle cx="12" cy="16.8" r=".6" fill="currentColor"/>',
        critical: '<path d="M7 7l10 10M17 7L7 17"/>',
    };
    const EMOJI_END = /\s*((?:\p{Extended_Pictographic}|️|‍)+)\s*$/u;
    const EMOJI_START = /^((?:\p{Extended_Pictographic}|️|‍)+)\s*/u;
    function showToast(message, type = 'info', opts = {}) {
        const container = document.getElementById('toastContainer');
        if (!container) return;
        if (type === 'error') type = 'critical';
        if (!TOAST_ICONS[type]) type = 'info';
        let title = String(message == null ? '' : message).trim();
        let sub = opts.sub || '';
        let art = opts.art || '';
        // a leading/trailing emoji becomes the picture on the right
        if (!art) {
            const e = EMOJI_END.exec(title) || EMOJI_START.exec(title);
            if (e) { art = e[1].replace(/️/g, ''); title = title.replace(e[0], '').trim(); }
        }
        if (!sub && title.length > 44) {
            const m = /^(.{6,60}?)(?:\s+[–—-]\s+|:\s+)(.+)$/.exec(title);
            if (m) { title = m[1]; sub = m[2].charAt(0).toUpperCase() + m[2].slice(1); }
        }
        // the same message twice in a row: just restart the timer
        const twin = [...container.children].find(t => t.dataset.key === `${type}|${title}|${sub}`);
        if (twin && twin._restart) { twin._restart(); return; }
        while (container.children.length >= 3) container.firstElementChild.remove();

        const ms = opts.ms || (type === 'critical' ? 8000 : sub ? 6000 : 4500);
        const toast = document.createElement('div');
        toast.className = `toast-notification ${type}`;
        toast.dataset.key = `${type}|${title}|${sub}`;
        toast.innerHTML = `
            <span class="tn-ico" aria-hidden="true"><svg viewBox="0 0 24 24">${TOAST_ICONS[type]}</svg></span>
            <div class="tn-txt"><strong></strong>${sub ? '<span></span>' : ''}</div>
            ${art ? '<span class="tn-art" aria-hidden="true"></span>' : ''}
            <button type="button" class="tn-x" aria-label="Schließen">×</button>
            <i class="tn-bar" aria-hidden="true"></i>`;
        toast.querySelector('strong').textContent = title;
        if (sub) toast.querySelector('.tn-txt span').textContent = sub;
        if (art) toast.querySelector('.tn-art').textContent = art;
        container.appendChild(toast);

        let left = ms, started = 0, timer = null;
        const bar = toast.querySelector('.tn-bar');
        const close = () => {
            clearTimeout(timer);
            toast.classList.remove('show');
            toast.classList.add('out');
            setTimeout(() => toast.remove(), 380);
        };
        const run = () => {
            started = Date.now();
            timer = setTimeout(close, left);
            bar.style.transition = 'none';
            bar.style.transform = `scaleX(${left / ms})`;
            void bar.offsetWidth;
            bar.style.transition = `transform ${left}ms linear`;
            bar.style.transform = 'scaleX(0)';
        };
        const pause = () => {
            if (!timer) return;
            clearTimeout(timer); timer = null;
            left = Math.max(800, left - (Date.now() - started));
            const k = left / ms;
            bar.style.transition = 'none';
            bar.style.transform = `scaleX(${k})`;
        };
        toast._restart = () => { clearTimeout(timer); timer = null; left = ms; run(); toast.classList.remove('bump'); void toast.offsetWidth; toast.classList.add('bump'); };
        toast.querySelector('.tn-x').addEventListener('click', close);
        toast.addEventListener('mouseenter', pause);
        toast.addEventListener('mouseleave', () => { if (!timer && toast.isConnected && !toast.classList.contains('out')) run(); });
        // swipe away (touch)
        let sx = null;
        toast.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; pause(); }, { passive: true });
        toast.addEventListener('touchmove', (e) => { if (sx == null) return; const dx = e.touches[0].clientX - sx; toast.style.transform = `translateX(${dx}px)`; toast.style.opacity = String(1 - Math.min(1, Math.abs(dx) / 220)); }, { passive: true });
        toast.addEventListener('touchend', (e) => {
            const dx = (e.changedTouches[0].clientX - (sx == null ? 0 : sx)); sx = null;
            if (Math.abs(dx) > 90) close(); else { toast.style.transform = ''; toast.style.opacity = ''; run(); }
        });
        requestAnimationFrame(() => { toast.classList.add('show'); run(); });
    }

    const ariaLiveRegion = document.getElementById('ariaLive');
    function announceToScreenReader(msg) {
        ariaLiveRegion.textContent = msg;
    }

    // Let the Flexity & bus intro play once per session (and every time the installed app starts)
    const BOOT_MIN_MS = (() => {
        try {
            const standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone;
            if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return 600;
            if (standalone || !sessionStorage.getItem('mvb_boot_seen')) {
                sessionStorage.setItem('mvb_boot_seen', '1');
                return 2600;
            }
        } catch (e) { /* ignore */ }
        return 900;
    })();
    let bootHideRequested = false;

    function hideLoadingScreen() {
        if (bootHideRequested) return;
        const wait = BOOT_MIN_MS - performance.now();
        if (wait > 0) {
            bootHideRequested = true;
            setTimeout(() => { bootHideRequested = false; hideLoadingScreen(); }, wait);
            return;
        }
        const loadingScreen = document.getElementById('app-loading-screen');
        if (loadingScreen) {
            if (loadingStatusInterval) {
                clearInterval(loadingStatusInterval);
                loadingStatusInterval = null;
            }
            loadingScreen.classList.add('fade-out');
            setTimeout(() => {
                loadingScreen.remove();
            }, 500);
        }
    }

    function renderOperator(operatorName, container) {
        if (!container) return;
        container.innerHTML = '';
        if (!operatorName) return;

        const opLower = operatorName.toLowerCase();
        let logoSrc = null;
        let altText = operatorName;

        // 1. HSB (Harzer Schmalspurbahnen / Brockenbahn) FIRST to prevent 'bahn' match!
        if (opLower.includes('hsb') || opLower.includes('harzer') || opLower.includes('brocken') || opLower.includes('selketal') || opLower.includes('harzquer')) {
            const badge = document.createElement('div');
            badge.className = 'operator-badge hsb-badge';
            badge.innerHTML = '<span class="op-icon">🚂</span> <span>HSB</span>';
            container.appendChild(badge);
            return;
        }

        if (opLower.includes('mvb') || opLower.includes('magdeburg')) {
            logoSrc = 'assets/logos/logo_mvb.png';
            altText = 'MVB';
        } else if (opLower === 'db' || opLower.includes('deutsche bahn') || opLower.includes('db regio') || opLower.includes('db fernverkehr') || opLower.includes('dostgo') || opLower.includes('s-bahn mitte') || opLower.includes('db start')) {
            logoSrc = 'assets/logos/logo_db.png';
            altText = 'Deutsche Bahn';
        } else if (opLower.includes('odeg') || opLower.includes('ostdeutsch')) {
            logoSrc = 'assets/logos/logo_odeg.png';
            altText = 'ODEG';
        } else if (opLower.includes('pvgs')) {
            logoSrc = 'assets/logos/logo_pvgs.png';
            altText = 'PVGS';
        } else if (opLower.includes('börde') || opLower.includes('boerde')) {
            logoSrc = 'assets/logos/logo_boerdebus.png';
            altText = 'BördeBus';
        } else if (opLower.includes('njl') || opLower.includes('jerichow')) {
            logoSrc = 'assets/logos/logo_njl.png';
            altText = 'NJL';
        } else if (opLower.includes('kvg') || opLower.includes('salzland')) {
            logoSrc = 'assets/logos/logo_kvg.png';
            altText = 'KVG';
        } else if (opLower.includes('flix')) {
            logoSrc = 'assets/logos/logo_flixbus.png';
            altText = 'FlixBus';
        } else if (opLower.includes('havag') || opLower.includes('halle')) {
            logoSrc = 'assets/logos/logo_havag.png';
            altText = 'HAVAG';
        } else if (opLower.includes('metronom')) {
            logoSrc = 'assets/logos/logo_metronom.png';
            altText = 'metronom';
        }

        if (logoSrc) {
            const img = document.createElement('img');
            img.src = logoSrc;
            img.alt = altText;
            img.className = 'operator-logo';
            container.appendChild(img);
        } else {
            const span = document.createElement('span');
            span.className = 'operator-text';
            span.textContent = operatorName;
            container.appendChild(span);
        }
    }

    function isMvbTram(type, line, operator) {
        if (type !== 'tram') return false;
        const op = (operator || '').toLowerCase();
        if (op && !op.includes('mvb') && !op.includes('magdeburg')) return false;
        return true;
    }

    function isMvbLine40to49(lineStr, operatorStr) {
        if (!lineStr) return false;
        const op = (operatorStr || 'MVB').toLowerCase();
        if (!op.includes('mvb') && !op.includes('magdeburg')) return false;
        const digits = lineStr.replace(/\D/g, '');
        return Boolean(digits && parseInt(digits, 10) >= 40 && parseInt(digits, 10) <= 49);
    }

    function computeEstimatedTimeStr(timeStr, delay) {
        if (!timeStr || delay === null || delay === undefined) return '';
        try {
            const [h, m] = timeStr.split(':').map(Number);
            const total = h * 60 + m + delay;
            const newH = (Math.floor(total / 60) % 24 + 24) % 24;
            const newM = (total % 60 + 60) % 60;
            return `${newH.toString().padStart(2, '0')}:${newM.toString().padStart(2, '0')}`;
        } catch (e) {
            return '';
        }
    }

    function updateDepartureCardDelay(journeyId, journeyData) {
        if (!journeyId) return;
        const escapedId = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(journeyId) : journeyId.replace(/([#;,.+*~':"!^$[\]()=>|@])/g, "\\$1");
        const card = document.querySelector(`.departure-card[data-journey-id="${escapedId}"]`);
        if (!card) return;

        let delay = null;
        if (journeyData.stops && journeyData.stops.length > 0) {
            const currentStop = journeyData.stops.find(s => 
                s.name.toLowerCase().includes(currentStation.name.toLowerCase()) ||
                currentStation.name.toLowerCase().includes(s.name.toLowerCase())
            );
            if (currentStop && currentStop.delay !== null && currentStop.delay !== undefined) {
                delay = currentStop.delay;
            } else {
                delay = journeyData.stops[0].delay;
            }
        }

        if (delay === null) return;

        const badge = card.querySelector('.delay-badge');
        if (badge) {
            if (delay < 0) {
                badge.className = 'delay-badge early';
                badge.textContent = `${delay} Min`;
            } else if (delay <= 1) {
                badge.className = 'delay-badge on-time';
                badge.textContent = 'pünktlich';
            } else if (delay < 5) {
                badge.className = 'delay-badge light-delay';
                badge.textContent = `+${delay} Min`;
            } else {
                badge.className = 'delay-badge heavy-delay';
                badge.textContent = `+${delay} Min`;
            }
        }

        const plannedEl = card.querySelector('.departure-time-planned');
        const existingEst = card.querySelector('.departure-time-estimated');
        if (delay === 0 && existingEst) existingEst.remove();
        if (plannedEl && delay !== 0) {
            const timeStr = plannedEl.textContent;
            const estimatedStr = computeEstimatedTimeStr(timeStr, delay);
            if (estimatedStr) {
                let estEl = card.querySelector('.departure-time-estimated');
                if (!estEl) {
                    estEl = document.createElement('span');
                    estEl.className = 'departure-time-estimated';
                    plannedEl.after(estEl);
                }
                estEl.textContent = `Erwartet: ${estimatedStr}`;
            }
        }
    }

    function updateClockWidgets() {
        const now = new Date();
        const timeStrLong = now.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        const timeStrShort = now.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
        const dateOptions = { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' };
        const dateStr = now.toLocaleDateString('de-DE', dateOptions);

        if (headerTime) headerTime.textContent = timeStrShort;
        if (widgetClockTime) widgetClockTime.textContent = timeStrLong;
        if (widgetClockDate) widgetClockDate.textContent = dateStr;
        const heroClock = document.getElementById('heroClock');
        if (heroClock) heroClock.textContent = `${timeStrShort} Uhr · ${now.toLocaleDateString('de-DE', { weekday: 'short', day: 'numeric', month: 'short' })}`;
    }

    function getGreeting() {
        const h = new Date().getHours();
        if (h < 5) return 'Gute Nacht';
        if (h < 11) return 'Guten Morgen';
        if (h < 17) return 'Guten Tag';
        if (h < 22) return 'Guten Abend';
        return 'Gute Nacht';
    }

    const HERO_TEXTS = {
        home: () => {
            const wt = currentTheme === 'wings' && window.MVBWingsTalk;      // Nacht-Design: her line instead
            return {
                eyebrow: wt && wt.isBirthday() ? 'Alles Gute 🖤' : `${getGreeting()} 👋`,
                title: 'Wohin geht\'s heute?',
                sub: wt ? wt.heroLine() : 'Live-Abfahrten, Verbindungen und Störungen für Magdeburg — werbefrei und in Echtzeit.'
            };
        },
        departures: () => ({
            eyebrow: 'Live-Abfahrtstafel',
            title: 'Abfahrten',
            sub: 'Echtzeit-Abfahrten mit Verspätungen, Ausfällen und Live-Position der Fahrzeuge – in Magdeburg und ganz Deutschland.'
        }),
        connections: () => ({
            eyebrow: 'Routenplaner',
            title: 'Verbindung suchen',
            sub: 'Von A nach B mit Tram, Bus und Bahn – deutschlandweit, mit Umstiegen, Preisen und Live-Verlauf.'
        })
    };

    function updateHeroTexts(view) {
        const factory = HERO_TEXTS[view];
        if (!factory) return;
        const t = factory();
        const eb = document.getElementById('heroEyebrow');
        const ti = document.getElementById('heroTitle');
        const su = document.getElementById('heroSub');
        if (eb) eb.textContent = t.eyebrow;
        if (ti) ti.textContent = t.title;
        if (su) su.textContent = t.sub;
    }
    clockInterval = setInterval(updateClockWidgets, 1000);
    updateClockWidgets();

    // Smooth scroll to results area
    function scrollToResults() {
        setTimeout(() => {
            mainResultsArea.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 80);
    }

    // -----------------------------------------------------------------------
    // Synchronized Tab Navigation (Desktop Header Menu + Mobile Bottom Tab Nav)
    // -----------------------------------------------------------------------
    function setPlanView(view) {
        view = view === 'routes' ? 'routes' : 'board';
        currentPlanView = view;
        try { localStorage.setItem('mvb_plan_mode', view); } catch (e) {}
        const board = document.getElementById('planBoard');
        const routes = document.getElementById('planRoutes');
        const isRoutes = view === 'routes';
        if (board) board.hidden = isRoutes;
        if (routes) routes.hidden = !isRoutes;
        if (formDepartures) formDepartures.setAttribute('data-mode', view);
        document.querySelectorAll('.plan-mode-btn').forEach(b => {
            const on = b.getAttribute('data-planmode') === view;
            b.classList.toggle('active', on);
            b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        const label = document.getElementById('submitLabel');
        if (label) label.textContent = isRoutes ? 'Verbindungen suchen' : 'Abfahrten zeigen';
        if (stationInput) stationInput.placeholder = isRoutes ? 'Start: Haltestelle oder Adresse…' : 'Haltestelle eingeben…';
        appContainer.setAttribute('data-planview', view);
        if (appContainer.getAttribute('data-view') === 'departures') updateHeroTexts(isRoutes ? 'connections' : 'departures');
        if (window.MVBRoutes) window.MVBRoutes.onViewChange(view);
    }
    document.querySelectorAll('.plan-mode-btn').forEach(b => {
        b.addEventListener('click', () => {
            const view = b.getAttribute('data-planmode');
            if (view === currentPlanView) return;
            setPlanView(view);
            if (view === 'routes' && destInput && !destInput.value.trim()) setTimeout(() => destInput.focus(), 60);
            if (view === 'board' && currentStation && currentStation.kind !== 'address') fetchDepartures();
        });
    });

    function switchTab(targetTabId) {
        switchTab.token = switchTab.token || 0;
        if (targetTabId === 'connections') {
            targetTabId = 'departures';
            setPlanView('routes');
        }
        if (connectionStopsInterval) {
            clearInterval(connectionStopsInterval);
            connectionStopsInterval = null;
        }
        if (appContainer.getAttribute('data-view') !== targetTabId) mvbAct('tab', { tab: targetTabId });
        appContainer.setAttribute('data-view', targetTabId);
        updateHeroTexts(targetTabId === 'departures' && currentPlanView === 'routes' ? 'connections' : targetTabId);

        // Live map: only poll while visible
        if (window.LiveMap) {
            if (targetTabId === 'map') setTimeout(() => window.LiveMap.show(), 140);
            else window.LiveMap.hide();
        }

        // Toggle hero section and inner forms depending on mode
        if (targetTabId === 'departures' || targetTabId === 'home') {
            heroSection.style.display = 'block';
            heroSection.hidden = false;
            formDepartures.hidden = false;
        } else {
            // Hide search card entirely for Alerts & Map networks
            heroSection.style.display = 'none';
            heroSection.hidden = true;
        }

        const currentActivePanel = document.querySelector('.result-tab-content:not([hidden])');
        const targetPanel = document.getElementById(`panel-${targetTabId}`);
        const token = ++switchTab.token;

        if (currentActivePanel === targetPanel && !switchTab.pending) return;

        if (currentActivePanel) {
            currentActivePanel.classList.add('fade-out');
            currentActivePanel.classList.remove('fade-in');
            switchTab.pending = true;
            
            setTimeout(() => {
                if (token !== switchTab.token) return;          // a newer tab change won – it cleans up
                switchTab.pending = false;
                // fast tapping used to leave two panels visible (one lying over the map so nothing could be tapped)
                document.querySelectorAll('.result-tab-content').forEach(p => {
                    if (p !== targetPanel) { p.hidden = true; p.classList.remove('fade-out', 'fade-in'); }
                });
                
                targetPanel.hidden = false;
                targetPanel.classList.add('fade-in');
                if (targetTabId === 'news') {
                    if (typeof closeNewsReader === 'function') closeNewsReader();
                    fetchNews();
                }
            }, 120);
        } else {
            switchTab.pending = false;
            targetPanel.hidden = false;
            targetPanel.classList.add('fade-in');
            if (targetTabId === 'news') {
                if (typeof closeNewsReader === 'function') closeNewsReader();
                fetchNews();
            }
        }

        // Sync Desktop Menu Buttons
        headerNavLinks.forEach(btn => {
            const target = btn.getAttribute('data-target');
            btn.classList.toggle('active', target === targetTabId);
        });

        // Sync Mobile Navigation Buttons
        tabButtonsMobile.forEach(btn => {
            const tab = btn.getAttribute('data-tab');
            if (tab === targetTabId) {
                btn.classList.add('active');
                btn.setAttribute('aria-selected', 'true');
            } else {
                btn.classList.remove('active');
                btn.setAttribute('aria-selected', 'false');
            }
        });

        announceToScreenReader(`Bereich ${targetTabId} geladen.`);
    }

    [...headerNavLinks, ...tabButtonsMobile].forEach(btn => {
        btn.addEventListener('click', () => {
            const targetTab = btn.getAttribute('data-target') || btn.getAttribute('data-tab');
            switchTab(targetTab);
            window.scrollTo({ top: 0, behavior: 'smooth' });
        });
    });

    // -----------------------------------------------------------------------
    // Autocomplete Input Setup
    // -----------------------------------------------------------------------
    const LOCAL_POPULAR_STATIONS = [
        {"id": "7393", "name": "Magdeburg, Hauptbahnhof/Willy-Brandt-Platz"},
        {"id": "8010224", "name": "Magdeburg Hbf"},
        {"id": "6929", "name": "Magdeburg, Hauptbahnhof/Kölner Platz"},
        {"id": "7333", "name": "Magdeburg, Alter Markt"},
        {"id": "7330", "name": "Magdeburg, Hasselbachplatz (Tram/Bus)"},
        {"id": "3846", "name": "Magdeburg, City Carré"},
        {"id": "2985", "name": "Magdeburg, ZOB"},
        {"id": "7306", "name": "Magdeburg, Sudenburg, Braunlager Str."},
        {"id": "7308", "name": "Magdeburg, Sudenburg, Kroatenweg"},
        {"id": "3666", "name": "Magdeburg, Reform"},
        {"id": "7343", "name": "Magdeburg, Reform, Werner-Seelenbinder-Str."},
        {"id": "7349", "name": "Magdeburg, Neustädter See"},
        {"id": "7414", "name": "Magdeburg, Buckau (Wasserwerk)"},
        {"id": "7320", "name": "Magdeburg, Diesdorf"},
        {"id": "7520", "name": "Magdeburg, Herrenkrug (Tram)"},
        {"id": "7517", "name": "Magdeburg, Kastanienstr."},
        {"id": "7389", "name": "Magdeburg, Olvenstedter Platz"},
        {"id": "5251", "name": "Magdeburg, Messegelände/Elbauenpark"},
        {"id": "7483", "name": "Magdeburg, Arenen"},
        {"id": "7528", "name": "Magdeburg, Barleber See (Tram/Bus)"}
    ];

    function setupAutocomplete(inputEl, suggestionsEl, clearBtnEl, onSelect, onEnter) {
        let debounceTimer;
        let lastQuery = '';
        let activeIndex = -1;

        const setExpanded = (open) => inputEl.setAttribute('aria-expanded', open ? 'true' : 'false');

        const highlight = (idx) => {
            const items = suggestionsEl.querySelectorAll('.suggestion-item');
            items.forEach((it, i) => it.classList.toggle('active', i === idx));
            activeIndex = idx;
            if (items[idx]) items[idx].scrollIntoView({ block: 'nearest' });
        };

        inputEl.addEventListener('keydown', (e) => {
            const items = suggestionsEl.querySelectorAll('.suggestion-item');
            const open = !suggestionsEl.hidden && items.length > 0;
            if (e.key === 'ArrowDown' && open) {
                e.preventDefault();
                highlight((activeIndex + 1) % items.length);
            } else if (e.key === 'ArrowUp' && open) {
                e.preventDefault();
                highlight(activeIndex <= 0 ? items.length - 1 : activeIndex - 1);
            } else if (e.key === 'Escape' && open) {
                suggestionsEl.hidden = true;
                setExpanded(false);
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (open && activeIndex >= 0 && items[activeIndex]) {
                    items[activeIndex].click();
                } else if (typeof onEnter === 'function') {
                    suggestionsEl.hidden = true;
                    setExpanded(false);
                    onEnter();
                }
            }
        });

        const renderSuggestions = (list) => {
            suggestionsEl.innerHTML = '';
            activeIndex = -1;
            if (!list || !list.length) {
                suggestionsEl.hidden = true;
                setExpanded(false);
                return;
            }
            const seenIds = new Set();
            const seenNames = new Set();
            const uniqueList = [];
            for (const station of list) {
                if (!station || !station.name) continue;
                const sid = String(station.id || '');
                const normName = station.name.trim().toLowerCase();
                if ((!sid || !seenIds.has(sid)) && !seenNames.has(normName)) {
                    if (sid) seenIds.add(sid);
                    seenNames.add(normName);
                    uniqueList.push(station);
                }
            }

            if (!uniqueList.length) {
                suggestionsEl.hidden = true;
                return;
            }

            uniqueList.forEach(station => {
                const li = document.createElement('li');
                li.className = 'suggestion-item' + (station.kind && station.kind !== 'stop' ? ' kind-' + station.kind : '');
                li.role = 'option';
                li.textContent = station.name;
                if (station.kind === 'address' || station.kind === 'poi') {
                    const tag = document.createElement('span');
                    tag.className = 'suggestion-kind';
                    tag.textContent = station.kind === 'address' ? 'Adresse' : 'Ort';
                    li.appendChild(tag);
                }
                li.addEventListener('mousedown', (e) => {
                    // Prevent input blur before click registers
                    e.preventDefault();
                });
                li.addEventListener('click', () => {
                    inputEl.value = station.name;
                    suggestionsEl.hidden = true;
                    setExpanded(false);
                    if (clearBtnEl) clearBtnEl.hidden = false;
                    onSelect(station);
                });
                suggestionsEl.appendChild(li);
            });
            suggestionsEl.hidden = false;
            setExpanded(true);
        };

        inputEl.addEventListener('input', () => {
            const query = inputEl.value.trim();
            lastQuery = query;

            if (clearBtnEl) {
                clearBtnEl.hidden = query.length === 0;
            }

            if (query.length < 1) {
                suggestionsEl.innerHTML = '';
                suggestionsEl.hidden = true;
                return;
            }

            // Instant 0ms local match or clear old list
            const queryLower = query.toLowerCase();
            const localMatches = LOCAL_POPULAR_STATIONS.filter(s => s.name.toLowerCase().includes(queryLower));
            renderSuggestions(localMatches);

            clearTimeout(debounceTimer);
            debounceTimer = setTimeout(async () => {
                try {
                    const res = await fetch(`${API_BASE}/search?q=${encodeURIComponent(query)}`);
                    const data = await res.json();
                    if (inputEl.value.trim() === lastQuery && data && data.length) {
                        renderSuggestions(data);
                    }
                } catch (err) {
                    console.error('Autocomplete Fehler:', err);
                }
            }, 80);
        });

        inputEl.addEventListener('focus', () => {
            const query = inputEl.value.trim();
            if (query.length >= 1) {
                const queryLower = query.toLowerCase();
                const localMatches = LOCAL_POPULAR_STATIONS.filter(s => s.name.toLowerCase().includes(queryLower));
                if (localMatches.length > 0) {
                    renderSuggestions(localMatches);
                }
            }
        });

        if (clearBtnEl) {
            clearBtnEl.addEventListener('click', () => {
                inputEl.value = '';
                lastQuery = '';
                suggestionsEl.innerHTML = '';
                suggestionsEl.hidden = true;
                clearBtnEl.hidden = true;
                inputEl.focus();
            });
        }

        document.addEventListener('click', (e) => {
            if (!inputEl.contains(e.target) && !suggestionsEl.contains(e.target)) {
                clearTimeout(debounceTimer);
                suggestionsEl.hidden = true;
            }
        });
    }

    setupAutocomplete(stationInput, stationSuggestions, clearStationBtn, (station) => {
        currentStation = station;
        if (currentPlanView === 'routes' && destInput && !destInput.value.trim()) {
            destInput.focus();
            return;
        }
        submitDepBtn.click();
    }, () => submitDepBtn.click());

    if (clearStationBtn && stationInput.value.trim()) clearStationBtn.hidden = false;

    // -----------------------------------------------------------------------
    // Filter Pills handling
    // -----------------------------------------------------------------------
    filterPills.forEach(pill => {
        pill.addEventListener('click', () => {
            const filterType = pill.getAttribute('data-filter');

            if (filterType === 'all') {
                activeFilters.all = true;
                activeFilters.tram = false;
                activeFilters.bus = false;
                activeFilters.sbahn = false;
                activeFilters.regional = false;
            } else {
                activeFilters.all = false;
                activeFilters[filterType] = !activeFilters[filterType];

                const filterKeys = ['tram', 'bus', 'sbahn', 'regional'];
                const activeCount = filterKeys.filter(k => activeFilters[k]).length;
                if (activeCount === 0 || activeCount === filterKeys.length) {
                    activeFilters.all = true;
                    activeFilters.tram = false;
                    activeFilters.bus = false;
                    activeFilters.sbahn = false;
                    activeFilters.regional = false;
                }
            }

            filterPills.forEach(p => {
                const type = p.getAttribute('data-filter');
                if (activeFilters[type]) {
                    p.classList.add('active');
                    p.setAttribute('aria-pressed', 'true');
                } else {
                    p.classList.remove('active');
                    p.setAttribute('aria-pressed', 'false');
                }
            });

            renderDepartures(departuresCache);
        });
    });

    // -----------------------------------------------------------------------
    // DateTime Controls & JETZT Live Update Engine
    // -----------------------------------------------------------------------
    setDateTimeToNow();

    nowBtn.addEventListener('click', () => {
        isNowModeActive = !isNowModeActive;
        nowBtn.classList.toggle('active', isNowModeActive);
        nowBtn.setAttribute('aria-pressed', isNowModeActive ? 'true' : 'false');
        
        if (isNowModeActive) {
            setDateTimeToNow();
            startLiveUpdateEngine();
            fetchDepartures();
            showToast('Live-Modus aktiv. Abfahrts-Countdowns werden aktualisiert.', 'success');
        } else {
            stopLiveUpdateEngine();
            showToast('Live-Modus beendet. Zeige statische Abfahrten.', 'info');
        }
    });

    [depDate, depTime, depDuration].forEach(input => {
        input.addEventListener('change', () => {
            if (isNowModeActive) {
                isNowModeActive = false;
                nowBtn.classList.remove('active');
                nowBtn.setAttribute('aria-pressed', 'false');
                stopLiveUpdateEngine();
            }
        });
    });

    function startLiveUpdateEngine() {
        if (nowInterval) clearInterval(nowInterval);
        if (silentFetchInterval) clearInterval(silentFetchInterval);

        nowInterval = setInterval(updateAllCountdowns, 1000);

        silentFetchInterval = setInterval(() => {
            if (isNowModeActive) {
                setDateTimeToNow();
            }
            if (isNowModeActive) {
                fetchDepartures(true);
            }
        }, 20000); // 20s
    }

    function stopLiveUpdateEngine() {
        if (!isNowModeActive) {
            if (nowInterval) {
                clearInterval(nowInterval);
                nowInterval = null;
            }
            if (silentFetchInterval) {
                clearInterval(silentFetchInterval);
                silentFetchInterval = null;
            }
            document.querySelectorAll('.departure-countdown').forEach(el => el.textContent = '');
        }
    }

    // -----------------------------------------------------------------------
    // Fetch and Render Departures
    // -----------------------------------------------------------------------
    function updateBoardHeader() {
        const nameEl = document.getElementById('boardStationName');
        const metaEl = document.getElementById('boardMeta');
        if (nameEl) nameEl.textContent = shortStationName(currentStation.name);
        const dot = document.querySelector('.board-live-dot');
        if (dot) dot.classList.toggle('stale', !!departuresStaleAt);
        if (metaEl) {
            const now = new Date();
            const t = now.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
            const count = departuresCache.length;
            const mode = isNowModeActive ? 'Live' : `ab ${depTime.value || '--:--'} Uhr`;
            metaEl.textContent = departuresStaleAt && window.MVBOffline
                ? `${count} ${count === 1 ? 'Abfahrt' : 'Abfahrten'} · Offline · Stand ${window.MVBOffline.stamp(departuresStaleAt)}`
                : `${count} ${count === 1 ? 'Abfahrt' : 'Abfahrten'} · ${mode} · aktualisiert ${t}`;
        }
    }

    // Offline-Modus: last saved departures of the current stop (see offline.js)
    let departuresStaleAt = 0;
    function showOfflineDepartures(dateVal, timeVal) {
        if (!window.MVBOffline || !currentStation) return false;
        const hit = window.MVBOffline.load('dep', currentStation.id);
        if (!hit || !Array.isArray(hit.data)) return false;
        const m = hit.meta || {};
        // "now" view: any saved list works (past trips drop out); fixed time: only the same query
        if (!(isNowModeActive ? m.now : (!m.now && m.date === dateVal && m.time === timeVal))) return false;
        departuresCache = hit.data;
        departuresStaleAt = hit.at;
        renderDepartures(departuresCache, true);
        updateBoardHeader();
        return true;
    }

    // Offline-Modus: last saved Linienverlauf of this trip
    function showOfflineJourney(id, dep, route, messages) {
        if (!window.MVBOffline || !id) return false;
        const hit = window.MVBOffline.load('jr', id);
        if (!hit || !hit.data || !Array.isArray(hit.data.stops)) return false;
        renderStopsTimelineHTML(hit.data, route, messages, false);
        try { markTripSegment(route, dep); } catch (e) { /* optional */ }
        if (window.MVBFormation && window.MVBFormation.setStops) { try { window.MVBFormation.setStops(route, hit.data.stops); } catch (e) { /* optional */ } }
        window.MVBOffline.banner(messages, hit.at, 'Gespeicherter Verlauf');
        return true;
    }

    async function fetchDepartures(silent = false) {
        if (!currentStation || !currentStation.id) return;
        const nameEl = document.getElementById('boardStationName');
        if (nameEl) nameEl.textContent = shortStationName(currentStation.name);
        
        if (!silent) {
            departuresLoading.hidden = false;
            departuresList.innerHTML = '';
            departuresEmpty.hidden = true;
        }

        const dateVal = depDate.value;
        const timeVal = depTime.value;
        const durationVal = depDuration.value;

        try {
            const url = `${API_BASE}/departures?station_id=${encodeURIComponent(currentStation.id)}&date=${dateVal}&time=${timeVal}&duration=${durationVal}&station_name=${encodeURIComponent(currentStation.name || '')}`;
            const res = await fetch(url);
            const data = await res.json();
            if (!Array.isArray(data)) {
                if (silent) { departuresLoading.hidden = true; return; }
                throw new Error((data && data.error) || 'Abfahrten nicht verfügbar');
            }
            departuresCache = data;
            departuresStaleAt = 0;
            departuresLoading.hidden = true;
            renderDepartures(departuresCache, silent);
            if (!silent) mvbAct('departures', { deps: data, station: currentStation && currentStation.name });
            updateBoardHeader();
            if (window.MVBOffline) {
                window.MVBOffline.save('dep', currentStation.id, data, { now: isNowModeActive, date: dateVal, time: timeVal, duration: durationVal, name: currentStation.name });
            }
            
            if (isInitialLoad) {
                isInitialLoad = false;
                hideLoadingScreen();
            }
        } catch (err) {
            console.error('Abfahrtsladefehler:', err);
            departuresLoading.hidden = true;
            // Funkloch / server asleep: show the last saved departures of this stop
            if (showOfflineDepartures(dateVal, timeVal)) {
                if (isInitialLoad) { isInitialLoad = false; hideLoadingScreen(); }
                return;
            }
            if (!silent) {
                departuresList.innerHTML = `<div class="error-card glass-card board-error"><strong>Die Abfahrten konnten nicht geladen werden.</strong><button type="button" class="routes-retry">Nochmal versuchen</button></div>`;
                const rb = departuresList.querySelector('.routes-retry');
                if (rb) rb.addEventListener('click', () => fetchDepartures());
            }
            // the loading screen is handled by the boot gate (server check) – no early hide on errors
            isInitialLoad = false;
        }
    }

    function renderDepartures(deps, silent = false) {
        if (silent) {
            departuresList.classList.add('no-animation');
        } else {
            departuresList.classList.remove('no-animation');
        }

        const now = new Date();
        const filtered = deps.filter(dep => {
            if (!activeFilters.all) {
                const lineLower = (dep.line || '').toLowerCase();
                const isTram = (dep.type === 'tram');
                if (dep.type === 'ubahn') return !!activeFilters.sbahn;
                if (dep.type === 'ferry') return !!activeFilters.bus;
                const isBus = (dep.type === 'bus' || dep.type === 'sev' || dep.isSEV);
                const isSbahn = (dep.type === 'sbahn' || lineLower.startsWith('s1') || lineLower.startsWith('s-bahn') || lineLower.startsWith('s 1'));
                const isRegio = (dep.type === 'regional' || dep.type === 'express' || dep.type === 'hsb');

                if (activeFilters.tram && isTram) return true;
                if (activeFilters.bus && isBus) return true;
                if (activeFilters.sbahn && isSbahn) return true;
                if (activeFilters.regional && isRegio) return true;
                return false;
            }
            
            if (isNowModeActive) {
                const depDate = getDepartureDate(dep.time, dep.day_offset || 0);
                const actualDepDate = new Date(depDate.getTime() + (dep.delay || 0) * 60000);
                if (actualDepDate - now < 0) {
                    return false;
                }
            }
            return true;
        });

        departuresList.innerHTML = '';
        if (departuresStaleAt && window.MVBOffline) window.MVBOffline.banner(departuresList, departuresStaleAt, 'Gespeicherte Abfahrten');

        if (!filtered.length) {
            departuresEmpty.hidden = false;
            return;
        }
        departuresEmpty.hidden = true;

        filtered.forEach((dep, idx) => {
            const card = document.createElement('div');
            card.className = 'departure-card';
            const isDiverted = dep.isDiverted || (dep.diversion && dep.diversion.isDiverted);
            if (dep.cancelled && !isDiverted) card.classList.add('cancelled');
            if (isDiverted) card.classList.add('diverted');
            card.style.setProperty('--i', idx);
            card.setAttribute('role', 'button');
            card.setAttribute('tabindex', '0');
            
            const cardJourneyId = dep.journey_id ? `${dep.journey_id}_${dep.time.replace(':', '')}_${idx}` : `dep_${dep.line.replace(/\s+/g, '')}_${dep.time.replace(':', '')}_${idx}`;
            dep.card_journey_id = cardJourneyId;
            card.setAttribute('data-journey-id', cardJourneyId);
            
            let stateText = '';
            if (dep.cancelled && !isDiverted) {
                stateText = 'Ausfall';
            } else if (isDiverted) {
                stateText = 'Umleitung ' + (dep.delay > 0 ? `+${dep.delay} Min` : 'pünktlich');
            } else {
                stateText = (dep.delay > 0 ? `Verspätung +${dep.delay} Minuten` : (dep.delay < 0 ? `Verfrühung ${dep.delay} Minuten` : 'pünktlich'));
            }
            card.setAttribute('aria-label', `${dep.line} nach ${dep.direction}, geplant ${dep.time}, ${stateText}`);

            const luminance = getLuminance(dep.lineColor);
            const textClass = luminance > 180 ? 'dark-text' : '';

            let delayBadgeHtml = '';
            if (dep.cancelled && !isDiverted) {
                delayBadgeHtml = `<span class="delay-badge cancelled">Ausfall</span>`;
            } else {
                if (dep.delay === null || dep.delay === undefined) {
                    delayBadgeHtml = `<span class="delay-badge no-realtime">keine Echtzeit</span>`;
                } else if (dep.delay < 0) {
                    delayBadgeHtml = `<span class="delay-badge early">${dep.delay} Min</span>`;
                } else if (dep.delay <= 1) {
                    delayBadgeHtml = `<span class="delay-badge on-time">pünktlich</span>`;
                } else if (dep.delay < 5) {
                    delayBadgeHtml = `<span class="delay-badge light-delay">+${dep.delay} Min</span>`;
                } else {
                    delayBadgeHtml = `<span class="delay-badge heavy-delay">+${dep.delay} Min</span>`;
                }
                if (isDiverted) {
                    delayBadgeHtml += ` <span class="delay-badge diversion">⚠️ Umleitung</span>`;
                }
            }

            const showEstimated = dep.delay && dep.delay !== 0 && dep.estimatedTime;
            const estimatedHtml = showEstimated 
                ? `<span class="departure-time-estimated">Erwartet: ${dep.estimatedTime}</span>`
                : '';

            const platformHtml = dep.platform 
                ? `<span class="departure-platform">${formatPlatform(dep.platform)}</span>`
                : '';

            const lineLower = (dep.line || '').toLowerCase().trim();
            const isSbahn = (dep.type === 'sbahn' || lineLower.startsWith('s-bahn') || /^s\s*\d+/.test(lineLower)) && !lineLower.startsWith('str') && !lineLower.startsWith('tram');
            const isHsb = (dep.type === 'hsb' || dep.operator === 'HSB' || lineLower.includes('hsb') || lineLower.includes('brocken'));
            const isSev = (dep.type === 'sev' || dep.isSEV);

            let badgeExtraClass = '';
            let lineIconHtml = '';
            if (isSbahn) {
                badgeExtraClass = 'sbahn-badge';
                lineIconHtml = '<span class="sbahn-symbol">S</span>';
            } else if (isHsb) {
                badgeExtraClass = 'hsb-badge';
                lineIconHtml = '<span class="hsb-icon">🚂</span>';
            }

            let sevTagHtml = '';
            if (isSev) {
                const sevLabel = dep.sevInfo || 'Schienenersatzverkehr';
                sevTagHtml = `<span class="departure-sev-tag" style="font-size:10.5px; font-weight:700; color:#EA580C; background:rgba(234,88,12,0.14); padding:2px 7px; border-radius:4px; border:1px solid rgba(234,88,12,0.4); margin-left:6px; display:inline-flex; align-items:center; gap:4px;" title="${sevLabel}">🚌 SEV Ersatzverkehr</span>`;
            }

            let directionHtml = '';
            if (isDiverted && dep.originalDirection && dep.originalDirection.toLowerCase().trim() !== dep.direction.toLowerCase().trim()) {
                directionHtml = `
                    <div class="departure-direction-wrap">
                        <span class="departure-direction original-strikethrough">${dep.originalDirection}</span>
                        <span class="departure-direction new-destination">${dep.direction}</span>
                        <span class="diversion-icon" title="Umleitung">⚠️</span>
                    </div>
                `;
            } else if (isDiverted) {
                directionHtml = `
                    <div class="departure-direction-wrap">
                        <span class="departure-direction">${dep.direction}</span>
                        <span class="diversion-icon" title="Umleitung">⚠️</span>
                    </div>
                `;
            } else {
                directionHtml = `<span class="departure-direction">${dep.direction}</span>`;
            }

            card.innerHTML = `
                <div class="line-badge ${textClass} ${badgeExtraClass}" style="background-color: ${dep.lineColor || '#018e4a'}">
                    ${lineIconHtml ? `${lineIconHtml} ` : ''}${dep.line}
                </div>
                <div class="departure-info">
                    <div style="display:flex; align-items:center; flex-wrap:wrap; gap:4px; min-width:0;">
                        ${directionHtml}
                        ${sevTagHtml}
                    </div>
                    ${platformHtml}
                </div>
                <div class="departure-time">
                    <span class="departure-time-planned">${dep.time}</span>
                    ${estimatedHtml}
                    <span class="departure-countdown" data-planned="${dep.time}" data-delay="${dep.delay || 0}" data-offset="${dep.day_offset}"></span>
                    ${delayBadgeHtml}
                </div>
            `;

            const selectAction = () => handleItemSelection(dep);
            card.addEventListener('click', selectAction);
            card.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    selectAction();
                }
            });

            departuresList.appendChild(card);
            if (window.MVBFormation) {
                try { window.MVBFormation.attach(card, dep, currentStation); } catch (e) { /* optional extra */ }
            }
        });

        if (isNowModeActive) {
            updateAllCountdowns();
        }
    }

    function getDepartureDate(timeStr, dayOffset = 0) {
        const [h, m] = timeStr.split(':').map(Number);
        const date = new Date();
        date.setHours(h, m, 0, 0);
        if (dayOffset) {
            date.setDate(date.getDate() + dayOffset);
        } else {
            const now = new Date();
            if (now.getHours() - h > 18) {
                date.setDate(date.getDate() + 1);
            } else if (h - now.getHours() > 18) {
                date.setDate(date.getDate() - 1);
            }
        }
        return date;
    }

    function updateAllCountdowns() {
        if (!isNowModeActive) return;

        const countdowns = document.querySelectorAll('.departure-countdown');

        countdowns.forEach(el => {
            const plannedTime = el.getAttribute('data-planned');
            const delay = parseInt(el.getAttribute('data-delay') || '0', 10);
            const dayOffset = parseInt(el.getAttribute('data-offset') || '0', 10);

            const depDate = getDepartureDate(plannedTime, dayOffset);
            const actualDepDate = new Date(depDate.getTime() + delay * 60000);
            const now = new Date();
            const diffMs = actualDepDate - now;

            if (diffMs < 0) {
                // Animate fade-out and slide-up before removing
                const card = el.closest('.departure-card');
                if (card && !card.classList.contains('fade-out-exit')) {
                    card.classList.add('fade-out-exit');
                    card.style.transition = 'all 0.5s ease';
                    card.style.opacity = '0';
                    card.style.transform = 'translateX(-20px)';
                    card.style.maxHeight = card.offsetHeight + 'px';
                    setTimeout(() => {
                        card.style.maxHeight = '0';
                        card.style.padding = '0';
                        card.style.margin = '0';
                        card.style.border = 'none';
                    }, 100);
                    setTimeout(() => {
                        card.remove();
                    }, 600);
                }
            } else if (diffMs < 60000) {
                const secs = Math.ceil(diffMs / 1000);
                el.textContent = `in ${secs} Sek`;
                el.classList.remove('departed');
                el.style.color = 'var(--primary-light)';
            } else {
                const mins = Math.ceil(diffMs / 60000);
                el.textContent = `in ${mins} Min`;
                el.classList.remove('departed');
                el.style.color = '';
            }
        });
    }

    startLiveUpdateEngine();
    fetchDepartures();

    // Trigger departures search from widget button
    async function resolveStationFromText(text) {
        const lower = text.toLowerCase();
        const local = LOCAL_POPULAR_STATIONS.find(s => s.name.toLowerCase() === lower) ||
                      getRecentStations().find(s => s.name.toLowerCase() === lower);
        if (local) return local;
        try {
            const res = await fetch(`${API_BASE}/search?q=${encodeURIComponent(text)}`);
            const data = await res.json();
            if (Array.isArray(data) && data.length) return data[0];
        } catch (e) {
            console.warn('Haltestellen-Auflösung fehlgeschlagen:', e);
        }
        const partial = LOCAL_POPULAR_STATIONS.find(s => s.name.toLowerCase().includes(lower));
        return partial || null;
    }

    submitDepBtn.addEventListener('click', async () => {
        const text = stationInput.value.trim();
        if (!text) {
            showToast('Bitte gib einen Haltestellennamen ein', 'warning');
            stationInput.focus();
            return;
        }
        const stationSuggestions = document.getElementById('stationSuggestions');
        if (stationSuggestions) stationSuggestions.hidden = true;

        if (!currentStation || text !== currentStation.name) {
            const resolved = await resolveStationFromText(text);
            if (!resolved) {
                showToast(`Haltestelle „${escapeHtml(text)}“ nicht gefunden`, 'warning');
                return;
            }
            currentStation = resolved;
            stationInput.value = resolved.name;
        }

        rememberStation(currentStation);
        switchTab('departures');
        if (currentPlanView === 'routes') {
            setPlanView('routes');
            if (!destInput.value.trim()) {
                showToast('Wohin soll\'s gehen? Trag bei „Nach“ ein Ziel ein', 'info');
                destInput.focus();
                return;
            }
            if (window.MVBRoutes) window.MVBRoutes.search();
            scrollToResults();
            return;
        }
        setPlanView('board');
        if (currentStation.kind === 'address') {
            departuresList.innerHTML = '';
            departuresEmpty.hidden = false;
            const et = departuresEmpty.querySelector('.empty-title');
            const es = departuresEmpty.querySelector('.empty-subtitle');
            if (et) et.textContent = 'Das ist eine Adresse';
            if (es) es.textContent = 'Abfahrten gibt es nur für Haltestellen. Mit einem Ziel bei „Nach“ findest du aber Verbindungen ab dieser Adresse.';
            return;
        }
        fetchDepartures();
        scrollToResults();
    });

    // -----------------------------------------------------------------------
    // Quick station chips (recently used, otherwise popular)
    // -----------------------------------------------------------------------
    const QUICK_DEFAULT_IDS = ['7393', '7333', '7330', '3846', '2985', '7349'];

    function getRecentStations() {
        try {
            const list = JSON.parse(localStorage.getItem('recent_stations') || '[]');
            return Array.isArray(list) ? list.filter(s => s && s.id && s.name) : [];
        } catch (e) {
            return [];
        }
    }

    function rememberStation(station) {
        if (!station || !station.id || !station.name) return;
        const list = getRecentStations().filter(s => String(s.id) !== String(station.id));
        list.unshift({ id: station.id, name: station.name, kind: station.kind });
        try { localStorage.setItem('recent_stations', JSON.stringify(list.slice(0, 6))); } catch (e) {}
        renderQuickStations();
    }

    function shortStationName(name) {
        return (name || '').replace(/^Magdeburg,\s*/, '').replace(/\s*\((Tram|Bus|Tram\/Bus)\)\s*$/i, '');
    }

    function renderQuickStations() {
        const wrap = document.getElementById('quickStations');
        if (!wrap) return;
        const recent = getRecentStations();
        const isRecent = recent.length > 0;
        const popular = QUICK_DEFAULT_IDS.map(id => LOCAL_POPULAR_STATIONS.find(s => s.id === id)).filter(Boolean);
        const recentIds = new Set(recent.map(s => String(s.id)));
        const list = [...recent, ...popular.filter(s => !recentIds.has(String(s.id)))].slice(0, 7);

        wrap.innerHTML = `<span class="quick-stations-label"><svg class="ico" aria-hidden="true"><use href="#${isRecent ? 'i-history' : 'i-star'}"/></svg>${isRecent ? 'Zuletzt' : 'Beliebt'}</span>`;
        if ('geolocation' in navigator) {                 // the nearest stop, right away
            const near = document.createElement('button');
            near.type = 'button';
            near.className = 'quick-station-chip nearby-chip';
            near.innerHTML = '<svg class="ico" aria-hidden="true"><use href="#i-locate"/></svg>In der Nähe';
            near.title = 'Nächste Haltestelle';
            near.addEventListener('click', () => { if (window.MVBNearby) window.MVBNearby.useNearest(near); });
            wrap.appendChild(near);
        }
        list.forEach(st => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'quick-station-chip';
            if (currentStation && String(currentStation.id) === String(st.id)) btn.classList.add('current');
            btn.textContent = shortStationName(st.name);
            btn.title = st.name;
            btn.addEventListener('click', () => {
                currentStation = { id: st.id, name: st.name, kind: st.kind };
                stationInput.value = st.name;
                if (clearStationBtn) clearStationBtn.hidden = false;
                if (currentPlanView === 'routes' && destInput && !destInput.value.trim()) { destInput.focus(); return; }
                submitDepBtn.click();
            });
            wrap.appendChild(btn);
        });
    }
    renderQuickStations();

    const boardRefreshBtn = document.getElementById('boardRefreshBtn');
    if (boardRefreshBtn) {
        boardRefreshBtn.addEventListener('click', () => {
            boardRefreshBtn.classList.add('spinning');
            fetchDepartures().finally(() => setTimeout(() => boardRefreshBtn.classList.remove('spinning'), 400));
        });
    }

    // -----------------------------------------------------------------------
    // Adaptive Detail View Dispatcher (Mobile Modal vs Desktop Right Panel)
    // -----------------------------------------------------------------------
    // -----------------------------------------------------------------------
    // Trip helpers for connections ("Fahrt verfolgen"): leg switcher, own realtime, ride segment
    // -----------------------------------------------------------------------
    function normStop(n) {
        return (n || '').toLowerCase().replace(/^magdeburg,\s*/, '').replace(/,\s*magdeburg$/, '')
            .replace(/\s*\((tram|bus|tram\/bus)\)/g, '').replace(/[^a-z0-9äöüß]/g, '');
    }

    async function resolveMvbMatch(dep) {
        if (!dep.matchMvb || dep._matchTried) return;
        dep._matchTried = true;
        try {
            const q = `stop=${encodeURIComponent(dep.station_name || '')}&line=${encodeURIComponent(dep.label || dep.line || '')}&time=${encodeURIComponent(dep.time || '')}&date=${encodeURIComponent(dep.date || '')}`;
            const res = await fetch(`${API_BASE}/journey/match?${q}`);
            const data = await res.json();
            if (data && data.journey_id) {
                dep.journey_id = data.journey_id;
                dep.ownRealtime = true;
            }
        } catch (e) { /* keep bahn.de trip */ }
    }

    function journeyQuery(dep) {
        const st = dep.station_name || (currentStation && currentStation.name) || '';
        let q = `journey_id=${encodeURIComponent(dep.journey_id)}&line=${encodeURIComponent(dep.line)}&direction=${encodeURIComponent(dep.direction)}&time=${encodeURIComponent(dep.time)}&delay=${encodeURIComponent(dep.delay || 0)}&station_name=${encodeURIComponent(st)}`;
        if (String(dep.journey_id || '').startsWith('db|') && dep.lineColor) q += `&color=${encodeURIComponent(dep.lineColor)}`;
        // service day of this departure (day_offset counts from today)
        const day = new Date(); day.setDate(day.getDate() + (dep.day_offset || 0));
        q += `&date=${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;
        return q + `&_=${Date.now()}`;
    }

    function renderLegSwitch(anchorEl, dep) {
        if (!anchorEl) return;
        let host = anchorEl.previousElementSibling && anchorEl.previousElementSibling.classList.contains('trip-leg-switch')
            ? anchorEl.previousElementSibling : null;
        if (!dep.tripLegs || !dep.tripLegs.length) {
            if (host) host.remove();
            return;
        }
        if (!host) {
            host = document.createElement('div');
            host.className = 'trip-leg-switch';
            host.setAttribute('role', 'tablist');
            host.setAttribute('aria-label', 'Teilstrecken');
            anchorEl.parentNode.insertBefore(host, anchorEl);
        }
        host.innerHTML = '';
        if (dep.tripConn && window.MVBRoutes) {
            const back = document.createElement('button');
            back.type = 'button';
            back.className = 'trip-leg-chip back';
            back.innerHTML = '<svg class="ico" aria-hidden="true"><use href="#i-arrow-left"/></svg><span>Ganze Fahrt</span>';
            back.addEventListener('click', () => window.MVBRoutes.followTrip(dep.tripConn));
            host.appendChild(back);
        }
        dep.tripLegs.forEach((leg, i) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'trip-leg-chip' + (i === dep.tripLegIndex ? ' active' : '');
            b.setAttribute('role', 'tab');
            b.setAttribute('aria-selected', i === dep.tripLegIndex ? 'true' : 'false');
            const dark = getLuminance(leg.lineColor) > 180;
            b.innerHTML = `<span class="trip-leg-badge${dark ? ' dark-text' : ''}" style="background:${escapeHtml(leg.lineColor || '#018e4a')}">${escapeHtml(leg.label || leg.line)}</span><span class="trip-leg-meta">${escapeHtml(leg.time || '')}</span>`;
            b.title = `${leg.line} Richtung ${leg.direction}`;
            b.addEventListener('click', () => { if (i !== dep.tripLegIndex) handleItemSelection(leg); });
            host.appendChild(b);
        });
    }

    function markTripSegment(routeContainer, dep) {
        if (!routeContainer || !dep.boardStop) return;
        const rows = Array.from(routeContainer.querySelectorAll('.journey-stop'));
        const b = normStop(dep.boardStop), a = normStop(dep.alightStop);
        let bi = rows.findIndex(r => normStop((r.querySelector('.stop-name') || {}).textContent) === b);
        if (bi < 0) bi = rows.findIndex(r => { const n = normStop((r.querySelector('.stop-name') || {}).textContent); return n && (n.includes(b) || b.includes(n)); });
        let ai = -1;
        rows.forEach((r, i) => {
            if (i <= bi) return;
            const n = normStop((r.querySelector('.stop-name') || {}).textContent);
            if (ai < 0 && n && (n === a || n.includes(a) || a.includes(n))) ai = i;
        });
        rows.forEach((r, i) => {
            r.classList.remove('trip-board', 'trip-alight', 'trip-ride', 'trip-outside');
            r.querySelectorAll('.trip-stop-tag').forEach(t => t.remove());
            if (bi < 0) return;
            const end = ai >= 0 ? ai : rows.length - 1;
            if (i === bi || i === ai) {
                r.classList.add(i === bi ? 'trip-board' : 'trip-alight');
                const info = r.querySelector('.stop-info');
                if (info) {
                    const tag = document.createElement('span');
                    tag.className = 'trip-stop-tag';
                    tag.textContent = i === bi ? 'Einstieg' : 'Ausstieg';
                    info.appendChild(tag);
                }
            } else if (i > bi && i < end) r.classList.add('trip-ride');
            else r.classList.add('trip-outside');
        });
    }

    // -----------------------------------------------------------------------
    // Whole-journey view ("Fahrt verfolgen"): boarding stop → stops → walk → next vehicle …
    // -----------------------------------------------------------------------
    function fmtTripDur(min) {
        min = Math.max(0, Math.round(min || 0));
        if (min < 60) return `${min} Min`;
        return `${Math.floor(min / 60)} Std${min % 60 ? ' ' + (min % 60) + ' Min' : ''}`;
    }

    function isoMs(iso) {
        const t = iso ? new Date(iso).getTime() : NaN;
        return isNaN(t) ? null : t;
    }

    function tripLegData(leg) {
        const today = new Date(); today.setHours(0, 0, 0, 0);
        const startDay = leg.from.plannedIso ? new Date(leg.from.plannedIso.slice(0, 10) + 'T00:00:00') : today;
        let dayOffset = Math.round((startDay - today) / 86400000);   // -1 = started yesterday
        let prev = null;
        const pts = [
            { name: leg.from.name, time: leg.from.planned, delay: leg.from.delay, platform: leg.from.rtPlatform || leg.from.platform, cancelled: leg.from.cancelled },
            ...(leg.stops || []).map(st => ({ name: st.name, time: st.planned, delay: st.delay, cancelled: st.cancelled })),
            { name: leg.to.name, time: leg.to.planned, delay: leg.to.delay, platform: leg.to.rtPlatform || leg.to.platform, cancelled: leg.to.cancelled },
        ].filter(p => p.time);
        const nowMs = Date.now();
        const stops = pts.map(p => {
            if (prev && p.time < prev) dayOffset += 1;
            prev = p.time;
            const [h, m] = p.time.split(':').map(Number);
            const d = new Date(today); d.setDate(d.getDate() + dayOffset); d.setHours(h, m, 0, 0);
            const at = d.getTime() + (p.delay || 0) * 60000;
            return {
                name: p.name, time: p.time, delay: p.delay == null ? null : p.delay,
                depDelay: p.delay == null ? null : p.delay, arrDelay: null,
                passed: at < nowMs, platform: p.platform || '', cancelled: !!p.cancelled,
                day_offset: dayOffset, isVehicleHere: false,
            };
        });
        return { line: leg.line, lineColor: leg.color, type: leg.type, operator: leg.operator, stops, messages: [] };
    }

    function tripTransitionEl(item, fromColor, toColor) {
        const el = document.createElement('div');
        let cls = 'trip-transition';
        let text;
        if (item.kind === 'walk') {
            cls += ' walk';
            text = `<strong>Fußweg ${escapeHtml(fmtTripDur(item.durationMin))}</strong>${item.distance ? ` · ${escapeHtml(item.distance)} m` : ''}<span>${escapeHtml(item.from.name)} → ${escapeHtml(item.to.name)}</span>`;
        } else {
            if (item.broken) cls += ' bad'; else if (item.risky) cls += ' warn';
            const how = item.inStation
                ? (item.walkMin ? `Umsteigen · ${escapeHtml(fmtTripDur(item.walkMin))} Fußweg im Bahnhof` : 'Umsteigen am selben Halt')
                : `Umsteigen · ${escapeHtml(fmtTripDur(item.walkMin))} Fußweg${item.distance ? ` (${escapeHtml(item.distance)} m)` : ''}`;
            let buf = '';
            if (item.bufferMin != null) {
                buf = item.broken ? 'Anschluss wahrscheinlich weg' : (item.risky ? `nur ${item.bufferMin} Min Puffer – knapp!` : `${item.bufferMin} Min Puffer`);
            }
            const where = (!item.inStation && item.at) ? `<span>zu ${escapeHtml(item.at)}</span>` : '';
            text = `<strong>${how}</strong>${buf ? `<span class="trip-buffer">${escapeHtml(buf)}</span>` : ''}${where}`;
        }
        el.className = cls;
        el.style.setProperty('--from', fromColor || 'var(--text-muted)');
        el.style.setProperty('--to', toColor || 'var(--text-muted)');
        el.innerHTML = `<span class="trip-transition-line" aria-hidden="true"></span>
            <span class="trip-transition-icon" aria-hidden="true"><svg class="ico"><use href="#${cls.includes('warn') || cls.includes('bad') ? 'i-alert' : (item.kind === 'transfer' && !item.walkMin ? 'i-swap' : 'i-walk')}"/></svg></span>
            <span class="trip-transition-text">${text}</span>`;
        return el;
    }

    function renderTripTimeline(c, ctx, routeEl, msgEl, animate) {
        routeEl.innerHTML = '';
        msgEl.innerHTML = '';
        const warn = c.cancelled ? 'Ein Teil dieser Fahrt fällt aus – such am besten eine Alternative.'
            : c.broken ? 'Ein Anschluss ist wegen Verspätung wahrscheinlich nicht mehr erreichbar.'
            : c.risky ? 'Achtung: ein Umstieg ist wegen Verspätung knapp.' : '';
        if (warn) {
            const a = document.createElement('div');
            a.className = 'alert-card glass-card critical';
            a.style.cssText = 'border-left-width:3px;padding:8px 12px;margin-bottom:12px;';
            a.innerHTML = `<div style="font-size:var(--font-size-sm);display:flex;gap:6px;align-items:center;font-weight:600;"><span>⚠️</span><span>${escapeHtml(warn)}</span></div>`;
            msgEl.appendChild(a);
        }
        const wrap = document.createElement('div');
        wrap.className = 'trip-view';
        routeEl.appendChild(wrap);
        const legs = c.legs || [];
        const colorAt = (idx, dir) => {
            for (let k = idx; k >= 0 && k < legs.length; k += dir) if (legs[k].kind === 'transit') return legs[k].color;
            return null;
        };
        const nowMs = Date.now();
        let activeFound = false;
        legs.forEach((leg, i) => {
            if (leg.kind !== 'transit') {
                wrap.appendChild(tripTransitionEl(leg, colorAt(i - 1, -1), colorAt(i + 1, 1)));
                return;
            }
            const dep = (ctx.legDeps || []).find(d => d._legIndex === i);
            const head = document.createElement('div');
            head.className = 'trip-leg-head';
            head.style.setProperty('--leg', leg.color);
            const dark = getLuminance(leg.color) > 180;
            const notes = (leg.notes || []).slice(0, 2).map(n => `<li>${escapeHtml(n)}</li>`).join('');
            head.innerHTML = `
                <span class="trip-leg-badge${dark ? ' dark-text' : ''}" style="background:${escapeHtml(leg.color)}">${escapeHtml(leg.label || leg.line)}</span>
                <span class="trip-leg-title"><strong>Richtung ${escapeHtml(leg.direction || '')}</strong><span>${escapeHtml([leg.operator, fmtTripDur(leg.durationMin)].filter(Boolean).join(' · '))}</span></span>
                ${dep ? '<button type="button" class="trip-line-btn">Linienverlauf</button>' : ''}
                ${notes ? `<ul class="trip-leg-notes">${notes}</ul>` : ''}`;
            const btn = head.querySelector('.trip-line-btn');
            if (btn && dep) btn.addEventListener('click', () => handleItemSelection(dep));
            wrap.appendChild(head);

            const host = document.createElement('div');
            host.className = 'trip-leg-track';
            wrap.appendChild(host);
            const scratch = document.createElement('div');
            const data = tripLegData(leg);
            renderStopsTimelineHTML(data, host, scratch, animate);
            const rows = host.querySelectorAll('.journey-stop');
            const tag = (row, text, cls) => {
                const info = row && row.querySelector('.stop-info');
                if (!info) return;
                const t = document.createElement('span');
                t.className = 'trip-stop-tag ' + cls;
                t.textContent = text;
                info.appendChild(t);
                row.classList.add(cls === 'board' ? 'trip-board' : 'trip-alight');
            };
            tag(rows[0], 'Einsteigen', 'board');
            tag(rows[rows.length - 1], i === legs.map(l => l.kind).lastIndexOf('transit') ? 'Ziel' : 'Aussteigen', 'alight');
            const start = isoMs(leg.from.iso), end = isoMs(leg.to.iso);
            const active = start != null && end != null && nowMs >= start - 2 * 60000 && nowMs <= end + 60000;
            host.classList.toggle('trip-idle', !active);
            if (active) activeFound = true;
        });
        if (animate) {
            setTimeout(() => {
                const cur = wrap.querySelector('.trip-leg-track:not(.trip-idle) .stop-dot.current');
                if (cur) cur.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }, 200);
        }
        return activeFound;
    }

    function openTripView(conn, ctx) {
        if (journeyDetailInterval) clearInterval(journeyDetailInterval);
        ctx = ctx || {};
        activeJourneyData = { tripView: true, conn, ctx, journey_id: 'trip-' + (ctx.key || '') };
        const desktop = isDesktopLayout() && appContainer.getAttribute('data-view') !== 'map';
        const els = desktop
            ? { route: detailsRoute, msgs: detailsMessages, title: detailsTitle, sub: detailsSubtitle, badge: detailsLineBadge, op: detailsOperator, remind: document.getElementById('detailsRemind') }
            : { route: journeyRoute, msgs: journeyMessages, title: journeyModalTitle, sub: modalDirection, badge: modalLineBadge, op: modalOperator, remind: document.getElementById('modalRemind') };
        if (desktop) {
            detailsPlaceholder.style.display = 'none';
            detailsContent.style.display = 'flex';
        } else {
            journeyModal.hidden = false;
            journeyLoading.hidden = true;
        }
        const c = conn;
        els.title.textContent = `${ctx.from || ''} → ${ctx.to || ''}`;
        const transfers = c.transfers ? `${c.transfers} Umstieg${c.transfers > 1 ? 'e' : ''}` : 'Direkt';
        els.sub.textContent = `${c.dep.rt || c.dep.planned} – ${c.arr.rt || c.arr.planned} · ${fmtTripDur(c.durationMin)} · ${transfers}`;
        els.badge.textContent = 'Fahrt';
        els.badge.style.backgroundColor = 'var(--primary)';
        els.badge.classList.remove('dark-text');
        if (els.op) els.op.innerHTML = '';
        const first = (ctx.legDeps || [])[0];
        if (window.MVBPush && els.remind) {
            if (first) window.MVBPush.renderReminder(els.remind, first, first.station_name);
            else els.remind.innerHTML = '';
        }
        if (window.MVBPin) window.MVBPin.render(document.getElementById(desktop ? 'detailsPin' : 'modalPin'), null);
        renderLegSwitch(els.route, {});
        if (window.MVBFormation) { try { window.MVBFormation.attachDetail(els.route, {}, null); } catch (e) { /* clears an old box */ } }
        const draw = (animate) => {
            const fresh = ctx.getFresh ? ctx.getFresh() : conn;
            renderTripTimeline(fresh, ctx, els.route, els.msgs, animate);
        };
        draw(true);
        if (!desktop) journeyModal.focus();
        journeyDetailInterval = setInterval(() => {
            if (activeJourneyData && activeJourneyData.tripView) draw(false);
        }, 30000);
    }

    function handleItemSelection(dep) {
        activeJourneyData = dep;
        mvbAct('journey', { dep });
        
        if (isDesktopLayout()) {
            openJourneyDesktopPanel(dep);
        } else {
            openJourneyMobileModal(dep);
        }
    }

    async function openJourneyDesktopPanel(dep) {
        if (journeyDetailInterval) clearInterval(journeyDetailInterval);
        
        detailsPlaceholder.style.display = 'none';
        detailsContent.style.display = 'flex';
        detailsRoute.innerHTML = '';
        detailsMessages.innerHTML = '';
        if (detailsOperator) detailsOperator.innerHTML = '';

        const cleanLineName = dep.line || '';
        const titlePrefix = cleanLineName.toLowerCase().startsWith('linie') ? '' : 'Linie ';
        detailsTitle.textContent = `${titlePrefix}${cleanLineName}`;
        detailsSubtitle.textContent = `Richtung ${dep.direction}`;
        if (window.MVBPush) window.MVBPush.renderReminder(document.getElementById('detailsRemind'), dep, dep.station_name || (currentStation && currentStation.name));
        if (window.MVBPin) window.MVBPin.render(document.getElementById('detailsPin'), dep, dep.station_name || (currentStation && currentStation.name));
        renderLegSwitch(detailsRoute, dep);
        if (window.MVBFormation) { try { window.MVBFormation.attachDetail(detailsRoute, dep, currentStation); } catch (e) { /* optional */ } }

        const luminance = getLuminance(dep.lineColor);
        detailsLineBadge.textContent = cleanLineName;
        detailsLineBadge.style.backgroundColor = dep.lineColor || '#018e4a';
        detailsLineBadge.classList.toggle('dark-text', luminance > 180);

        const targetId = dep.card_journey_id || dep.journey_id;

        const loadDetails = async (isQuiet = false) => {
            try {
                await resolveMvbMatch(dep);
                const queryParams = journeyQuery(dep);
                const res = await fetch(`${API_BASE}/journey?${queryParams}`);
                const data = await res.json();
                
                if (activeJourneyData && (activeJourneyData.card_journey_id || activeJourneyData.journey_id) === targetId) {
                    if (data.line) {
                        const finalLine = data.line;
                        const pfx = finalLine.toLowerCase().startsWith('linie') ? '' : 'Linie ';
                        detailsTitle.textContent = `${pfx}${finalLine}`;
                        detailsLineBadge.textContent = finalLine;
                    }
                    if (data.direction) {
                        const isDiv = data.isDiverted || (data.diversion && data.diversion.isDiverted);
                        const dirSub = isDiv ? `Richtung ${data.direction} (Umleitung)` : `Richtung ${data.direction}`;
                        detailsSubtitle.textContent = dirSub;
                    }
                    if (data.lineColor) {
                        detailsLineBadge.style.backgroundColor = data.lineColor;
                        const lum = getLuminance(data.lineColor);
                        detailsLineBadge.classList.toggle('dark-text', lum > 180);
                    }
                    renderStopsTimelineHTML(data, detailsRoute, detailsMessages, !isQuiet);
                    if (window.MVBOffline) { window.MVBOffline.clearBanner(detailsMessages); if (data && Array.isArray(data.stops)) window.MVBOffline.save('jr', targetId, data); }
                    if (window.MVBFormation && window.MVBFormation.setStops) { try { window.MVBFormation.setStops(detailsRoute, data.stops); } catch (e) { /* optional */ } }
                if (window.MVBPin) window.MVBPin.setStops(document.getElementById('detailsPin'), data.stops);
                    markTripSegment(detailsRoute, dep);
                    updateDepartureCardDelay(targetId, data);
                    renderOperator(data.operator, detailsOperator);
                }
            } catch (err) {
                console.error('Desktop-Details Ladefehler:', err);
                if (showOfflineJourney(targetId, dep, detailsRoute, detailsMessages)) return;
                if (!isQuiet) {
                    detailsRoute.innerHTML = '<div class="error-card glass-card">Verlauf konnte nicht geladen werden.</div>';
                }
            }
        };

        await loadDetails();
        journeyDetailInterval = setInterval(() => loadDetails(true), 30000);
    }

    async function openJourneyMobileModal(dep) {
        if (journeyDetailInterval) clearInterval(journeyDetailInterval);

        journeyModal.hidden = false;
        journeyLoading.hidden = false;
        journeyRoute.innerHTML = '';
        journeyMessages.innerHTML = '';
        if (modalOperator) modalOperator.innerHTML = '';

        const cleanLineName = dep.line || '';
        const titlePrefix = cleanLineName.toLowerCase().startsWith('linie') ? '' : 'Linie ';
        journeyModalTitle.textContent = `${titlePrefix}${cleanLineName}`;
        modalDirection.textContent = `Richtung ${dep.direction}`;
        if (window.MVBPush) window.MVBPush.renderReminder(document.getElementById('modalRemind'), dep, dep.station_name || (currentStation && currentStation.name));
        if (window.MVBPin) window.MVBPin.render(document.getElementById('modalPin'), dep, dep.station_name || (currentStation && currentStation.name));
        renderLegSwitch(journeyRoute, dep);
        if (window.MVBFormation) { try { window.MVBFormation.attachDetail(journeyRoute, dep, currentStation); } catch (e) { /* optional */ } }

        const luminance = getLuminance(dep.lineColor);
        modalLineBadge.textContent = cleanLineName;
        modalLineBadge.style.backgroundColor = dep.lineColor || '#018e4a';
        modalLineBadge.classList.toggle('dark-text', luminance > 180);

        journeyModal.focus();

        const mobTargetId = dep.card_journey_id || dep.journey_id;

        const loadDetails = async (isQuiet = false) => {
            if (!isQuiet) {
                journeyLoading.hidden = false;
            }
            try {
                await resolveMvbMatch(dep);
                const queryParams = journeyQuery(dep);
                const res = await fetch(`${API_BASE}/journey?${queryParams}`);
                const data = await res.json();
                
                if (journeyModal.hidden) return;
                
                journeyLoading.hidden = true;
                if (data.line) {
                    const finalLine = data.line;
                    const pfx = finalLine.toLowerCase().startsWith('linie') ? '' : 'Linie ';
                    journeyModalTitle.textContent = `${pfx}${finalLine}`;
                    modalLineBadge.textContent = finalLine;
                }
                if (data.direction) {
                    const isDiv = data.isDiverted || (data.diversion && data.diversion.isDiverted);
                    const dirSub = isDiv ? `Richtung ${data.direction} (Umleitung)` : `Richtung ${data.direction}`;
                    modalDirection.textContent = dirSub;
                }
                if (data.lineColor) {
                    modalLineBadge.style.backgroundColor = data.lineColor;
                    const lum = getLuminance(data.lineColor);
                    modalLineBadge.classList.toggle('dark-text', lum > 180);
                }
                renderStopsTimelineHTML(data, journeyRoute, journeyMessages, !isQuiet);
                if (window.MVBOffline) { window.MVBOffline.clearBanner(journeyMessages); if (data && Array.isArray(data.stops)) window.MVBOffline.save('jr', mobTargetId, data); }
                if (window.MVBFormation && window.MVBFormation.setStops) { try { window.MVBFormation.setStops(journeyRoute, data.stops); } catch (e) { /* optional */ } }
                if (window.MVBPin) window.MVBPin.setStops(document.getElementById('modalPin'), data.stops);
                markTripSegment(journeyRoute, dep);
                updateDepartureCardDelay(mobTargetId, data);
                renderOperator(data.operator, modalOperator);
            } catch (err) {
                console.error('Mobile-Modal Ladefehler:', err);
                journeyLoading.hidden = true;
                if (!journeyModal.hidden && showOfflineJourney(mobTargetId, dep, journeyRoute, journeyMessages)) return;
                if (!isQuiet) {
                    journeyRoute.innerHTML = '<div class="error-card glass-card">Verlauf konnte nicht geladen werden.</div>';
                }
            }
        };

        await loadDetails();
        journeyDetailInterval = setInterval(() => loadDetails(true), 30000);
    }

    function getRelativeOffset(element, parent) {
        let top = 0;
        let left = 0;
        let el = element;
        while (el && el !== parent) {
            top += el.offsetTop;
            left += el.offsetLeft;
            el = el.offsetParent;
        }
        return { top, left };
    }

    function animateVehicleMarker(routeContainer, type, data) {
        if (!data || !data.stops || !data.stops.length) return;

        const stopDoms = routeContainer.querySelectorAll('.journey-stop');
        if (data.stops.length !== stopDoms.length) return;

        // Cancel any existing animation frame request for this container
        if (routeContainer._animationFrameId) {
            clearTimeout(routeContainer._animationFrameId);
            routeContainer._animationFrameId = null;
        }

        // Parse all stop actual times to timestamps
        const stopTimes = data.stops.map(stop => {
            const now = new Date();
            const [h, m] = stop.time.split(':').map(Number);
            const stopDate = new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, m, 0, 0);
            if (stop.day_offset) {
                stopDate.setDate(stopDate.getDate() + stop.day_offset);
            }
            const delay = stop.delay || 0;
            return stopDate.getTime() + (delay * 60 * 1000);
        });

        // Find or create the floating marker
        let marker = routeContainer.querySelector('.vehicle-floating-marker');
        if (!marker) {
            marker = document.createElement('div');
            marker.className = 'vehicle-floating-marker';
            marker.style.position = 'absolute';
            marker.style.zIndex = '15';
            marker.style.transform = 'translate(-50%, -50%)';
            marker.style.pointerEvents = 'none';
            routeContainer.appendChild(marker);
        }

        // ---- exactly how far the vehicle is: progress card above the timeline + a pin on the track
        let pin = routeContainer.querySelector('.vehicle-now-pin');
        if (!pin) {
            pin = document.createElement('div');
            pin.className = 'vehicle-now-pin';
            pin.setAttribute('aria-hidden', 'true');
            routeContainer.appendChild(pin);
        }
        let card = routeContainer.previousElementSibling;
        if (!card || !card.classList.contains('trip-progress')) {
            card = document.createElement('div');
            card.className = 'trip-progress';
            card.setAttribute('role', 'status');
            card.innerHTML = `
                <div class="tp-status"><span class="tp-live" aria-hidden="true"></span><span class="tp-status-text"></span></div>
                <div class="tp-bar" aria-hidden="true"><div class="tp-fill"></div><div class="tp-ticks"></div><div class="tp-vehicle"></div></div>
                <div class="tp-meta"><span class="tp-done"></span><strong class="tp-pct"></strong><span class="tp-left"></span></div>
                <div class="tp-next" hidden><div class="tp-next-row"><span class="tp-next-text"></span><span class="tp-next-eta"></span></div><div class="tp-seg"><i></i></div></div>
                <div class="tp-note" hidden></div>`;
            if (routeContainer.parentNode) {
                routeContainer.parentNode.querySelectorAll(':scope > .trip-progress').forEach(old => old.remove());
                routeContainer.parentNode.insertBefore(card, routeContainer);
            }
        }
        const tpColor = (stopDoms[0] && stopDoms[0].style.getPropertyValue('--timeline-color').trim()) || data.lineColor || getLineColor(data.line) || 'var(--primary)';
        card.style.setProperty('--tp-color', tpColor);
        pin.style.setProperty('--tp-color', tpColor);
        const t0 = stopTimes[0], tEnd = stopTimes[stopTimes.length - 1];
        card.querySelector('.tp-ticks').innerHTML = stopTimes.map((t, i) => {
            const pct = tEnd > t0 ? ((t - t0) / (tEnd - t0)) * 100 : 0;
            return `<i style="left:${pct.toFixed(2)}%"${i === 0 || i === stopTimes.length - 1 ? ' class="end"' : ''}></i>`;
        }).join('');
        const hasRt = data.stops.some(st => st.delay !== null && st.delay !== undefined);
        const note = card.querySelector('.tp-note');
        note.hidden = hasRt;
        note.textContent = hasRt ? '' : 'Ohne Echtzeit – Position nach Fahrplan berechnet';
        const shortName = (n) => String(n || '').replace(/^Magdeburg,\s*/, '');
        const minTxt = (ms) => { const m = Math.max(0, Math.round(ms / 60000)); return m < 1 ? 'unter 1 Min' : (m < 60 ? `${m} Min` : `${Math.floor(m / 60)} Std ${m % 60} Min`); };
        let lastCardKey = '';

        const opStr = (data.operator || '').toLowerCase();
        const lineStr = (data.line || '').toLowerCase();
        const isHsb = (data.operator === 'HSB' || type === 'hsb' || lineStr.includes('hsb') || lineStr.includes('brocken') || opStr.includes('harzer'));
        
        // Distinguish Magdeburg MVB trams from other cities (e.g. Halle/HAVAG, Leipzig/LVB, Berlin/BVG)
        const isOtherCityOp = opStr.includes('havag') || opStr.includes('halle') || opStr.includes('lvb') || opStr.includes('bvg') || opStr.includes('berlin') || opStr.includes('dvb') || opStr.includes('dresden') || opStr.includes('evag') || opStr.includes('erfurt') || opStr.includes('jena') || opStr.includes('potsdam') || opStr.includes('cottbus');
        
        let hasOtherCityStop = false;
        if (data.stops && data.stops.length > 0) {
            hasOtherCityStop = data.stops.some(s => {
                const sn = (s.name || '').toLowerCase();
                // Exclude Magdeburger streets named after other cities (Leipziger Str., Hallesche Str., Berliner Chaussee, Dresdener Str.)
                if (sn.includes('leipziger') || sn.includes('hallesche') || sn.includes('berliner') || sn.includes('dresdener')) {
                    return false;
                }
                return sn.includes('halle (') || sn.includes('halle,') || sn.includes('leipzig,') || sn.includes('leipzig hbf') || sn.includes('berlin,') || sn.includes('berlin hbf') || sn.includes('dresden,') || sn.includes('erfurt,') || sn.includes('jena,') || sn.includes('potsdam,') || sn.includes('cottbus,');
            });
        }

        const isMvbTramLine = ['1', '2', '3', '4', '5', '6', '8', '9', '10', '13'].some(l => lineStr.replace(/\D/g, '') === l);
        const isExplicitMvb = opStr.includes('mvb') || opStr.includes('magdeburg');
        const isMvbTram = (type === 'tram' && !isOtherCityOp && !hasOtherCityStop && (isExplicitMvb || isMvbTramLine || !opStr));
        const isMvbBus = ((type === 'bus' || type === 'sev' || data.isSEV) && !isOtherCityOp && !hasOtherCityStop && (isExplicitMvb || !opStr || ['51', '52', '53', '54', '56', '57', '58', '59', '61', '66', '69', '71', '72', '73', '40', '41', '42', '43', '44', '45', '46', '47', '48', '49'].some(l => lineStr.replace(/\D/g, '') === l)));
        const isSbahn = (type === 'sbahn' || lineStr.startsWith('s1') || lineStr.startsWith('s-bahn') || lineStr.startsWith('s 1')) && !lineStr.startsWith('str') && !lineStr.startsWith('tram');
        const isSev = (type === 'sev' || data.isSEV || lineStr.startsWith('sev'));

        // Draw the line as rails (tram/train) or as a road (bus/SEV)
        const isRoadVehicle = isMvbBus || isSev || type === 'bus';
        routeContainer.classList.toggle('track-road', isRoadVehicle);
        routeContainer.classList.toggle('track-rail', !isRoadVehicle);

        if (isMvbTram) {
            // which tram type runs on the line: NGT8D on 1, 2, 4, 5, 6, 10 – Flexity on 3, 8, 9 (and otherwise)
            const tramNo = (lineStr.replace(/^(str(aßenbahn)?|tram)\s*/, '').match(/^\d+/) || [''])[0];
            const ngt8d = ['1', '2', '4', '5', '6', '10'].includes(tramNo);
            marker.className = 'vehicle-floating-marker tram-mvb-marker' + (ngt8d ? ' is-ngt8d' : '');
            marker.innerHTML = ngt8d
                ? '<img src="assets/tram_ngt8d_v2.webp" alt="MVB NGT8D" class="vehicle-marker-img">'
                : '<img src="assets/tram_mvb.webp" alt="MVB Flexity" class="vehicle-marker-img">';
            marker.style.fontSize = '';
        } else if (isMvbBus) {
            marker.className = 'vehicle-floating-marker bus-mvb-marker';
            marker.innerHTML = '<img src="assets/bus_mvb.webp" alt="MVB Bus" class="vehicle-marker-img">';
            marker.style.fontSize = '';
        } else if (isHsb) {
            marker.className = 'vehicle-floating-marker hsb-marker';
            marker.textContent = '🚂';
            marker.style.fontSize = '1.3rem';
        } else if (isSbahn) {
            marker.className = 'vehicle-floating-marker sbahn-marker';
            marker.innerHTML = '<span class="sbahn-marker-circle">S</span>';
            marker.style.fontSize = '';
        } else if (isSev) {
            marker.className = 'vehicle-floating-marker sev-marker';
            marker.textContent = '🚌';
            marker.style.fontSize = '1.2rem';
        } else if (type === 'tram') {
            marker.className = 'vehicle-floating-marker';
            marker.textContent = '🚋';
            marker.style.fontSize = '1.3rem';
        } else if (type === 'bus') {
            marker.className = 'vehicle-floating-marker';
            marker.textContent = '🚌';
            marker.style.fontSize = '1.2rem';
        } else if (type === 'express') {
            marker.className = 'vehicle-floating-marker';
            marker.textContent = '🚄';
            marker.style.fontSize = '1.2rem';
        } else {
            marker.className = 'vehicle-floating-marker';
            marker.textContent = '🚆';
            marker.style.fontSize = '1.2rem';
        }

        function updatePosition() {
            if (!document.body.contains(routeContainer)) {
                return;
            }

            const nowMs = Date.now();
            let activeStopIdx = -1;
            let interpolationFraction = 0;

            if (nowMs <= stopTimes[0]) {
                activeStopIdx = 0;
                interpolationFraction = 0;
            } else if (nowMs >= stopTimes[stopTimes.length - 1]) {
                activeStopIdx = stopTimes.length - 1;
                interpolationFraction = 0;
            } else {
                for (let i = 0; i < stopTimes.length - 1; i++) {
                    if (nowMs >= stopTimes[i] && nowMs <= stopTimes[i+1]) {
                        activeStopIdx = i;
                        const duration = stopTimes[i+1] - stopTimes[i];
                        interpolationFraction = duration > 0 ? (nowMs - stopTimes[i]) / duration : 1;
                        break;
                    }
                }
            }

            // ---- progress card + pin
            const total = Math.max(1, tEnd - t0);
            const frac = Math.min(1, Math.max(0, (nowMs - t0) / total));
            const lastI = stopTimes.length - 1;
            const atStop = activeStopIdx >= 0 && nowMs >= stopTimes[activeStopIdx] && nowMs - stopTimes[activeStopIdx] < 30000;
            const nextIdx = nowMs < t0 ? 0 : (nowMs >= tEnd ? -1 : Math.min(lastI, activeStopIdx + 1));
            const passedCount = stopTimes.filter(t => t <= nowMs).length;
            let status;
            if (nowMs < t0) status = `Noch nicht losgefahren · Abfahrt in ${minTxt(t0 - nowMs)}`;
            else if (nowMs >= tEnd) status = `<b>Angekommen</b> in ${escapeHtml(shortName(data.stops[lastI].name))}`;
            else if (atStop) status = `<b>Hält gerade</b> an ${escapeHtml(shortName(data.stops[activeStopIdx].name))}`;
            else status = `<b>Unterwegs</b> ${escapeHtml(shortName(data.stops[activeStopIdx].name))} <span class="tp-arrow">→</span> ${escapeHtml(shortName(data.stops[activeStopIdx + 1].name))}`;
            const pctTxt = `${Math.round(frac * 100)} %`;
            const cardKey = [status, pctTxt, passedCount, Math.round((tEnd - nowMs) / 60000), nextIdx, nextIdx >= 0 ? Math.round((stopTimes[nextIdx] - nowMs) / 60000) : ''].join('|');
            card.querySelector('.tp-fill').style.width = `${(frac * 100).toFixed(2)}%`;
            card.querySelector('.tp-vehicle').style.left = `${(frac * 100).toFixed(2)}%`;
            card.classList.toggle('is-done', nowMs >= tEnd);
            card.classList.toggle('is-waiting', nowMs < t0);
            if (cardKey !== lastCardKey) {
                lastCardKey = cardKey;
                card.querySelector('.tp-status-text').innerHTML = status;
                card.querySelector('.tp-pct').textContent = pctTxt;
                card.querySelector('.tp-done').textContent = `${passedCount} von ${stopTimes.length} Halten`;
                card.querySelector('.tp-left').textContent = nowMs >= tEnd ? 'Fahrt beendet' : `noch ${minTxt(tEnd - nowMs)} bis ${shortName(data.stops[lastI].name)}`;
                const nx = card.querySelector('.tp-next');
                nx.hidden = nextIdx < 0;
                if (nextIdx >= 0) {
                    const eta = stopTimes[nextIdx] - nowMs;
                    nx.querySelector('.tp-next-text').innerHTML = `Nächster Halt <b>${escapeHtml(shortName(data.stops[nextIdx].name))}</b>`;
                    nx.querySelector('.tp-next-eta').textContent = eta <= 30000 ? 'jetzt' : `in ${minTxt(eta)}`;
                }
                card.setAttribute('aria-label', `${card.querySelector('.tp-status-text').textContent}, ${pctTxt} der Fahrt geschafft`);
            }
            const seg = card.querySelector('.tp-seg i');
            if (seg) seg.style.width = `${nowMs < t0 || nowMs >= tEnd || atStop ? (nowMs >= tEnd ? 100 : 0) : (interpolationFraction * 100).toFixed(1)}%`;
            // stop rows: passed / next with ETA
            stopDoms.forEach((sDom, idx) => {
                sDom.classList.toggle('is-passed', stopTimes[idx] <= nowMs && !(atStop && idx === activeStopIdx));
                sDom.classList.toggle('is-here', atStop && idx === activeStopIdx);
                const isNext = idx === nextIdx && !atStop;
                sDom.classList.toggle('is-next', isNext);
                let eta = sDom.querySelector('.stop-eta');
                if (isNext) {
                    if (!eta) { eta = document.createElement('span'); eta.className = 'stop-eta'; const nm = sDom.querySelector('.stop-name'); if (nm) nm.appendChild(eta); }
                    const ms = stopTimes[idx] - nowMs;
                    const txt = ms <= 30000 ? 'jetzt' : `in ${minTxt(ms)}`;
                    if (eta.textContent !== txt) eta.textContent = txt;
                } else if (eta) eta.remove();
            });

            // Update dot visual classes dynamically
            stopDoms.forEach((sDom, idx) => {
                const dotEl = sDom.querySelector('.stop-dot');
                if (dotEl) {
                    dotEl.classList.remove('current', 'passed', 'future');
                    if (idx < activeStopIdx) {
                        dotEl.classList.add('passed');
                    } else if (idx === activeStopIdx) {
                        dotEl.classList.add('current');
                    } else {
                        dotEl.classList.add('future');
                    }
                }
            });

            let targetTop, targetLeft;
            const dotCurrent = stopDoms[activeStopIdx].querySelector('.stop-dot');

            if (interpolationFraction === 0 || activeStopIdx === stopTimes.length - 1) {
                const coords = getRelativeOffset(dotCurrent, routeContainer);
                targetTop = coords.top + dotCurrent.offsetHeight / 2;
                targetLeft = coords.left + dotCurrent.offsetWidth / 2;
            } else {
                const dotNext = stopDoms[activeStopIdx + 1].querySelector('.stop-dot');
                const coordsCurrent = getRelativeOffset(dotCurrent, routeContainer);
                const coordsNext = getRelativeOffset(dotNext, routeContainer);

                const topCurrent = coordsCurrent.top + dotCurrent.offsetHeight / 2;
                const leftCurrent = coordsCurrent.left + dotCurrent.offsetWidth / 2;

                const topNext = coordsNext.top + dotNext.offsetHeight / 2;
                const leftNext = coordsNext.left + dotNext.offsetWidth / 2;

                targetTop = topCurrent + (topNext - topCurrent) * interpolationFraction;
                targetLeft = leftCurrent + (leftNext - leftCurrent) * interpolationFraction;
            }

            marker.style.left = targetLeft + 'px';
            // exact position of the vehicle's front on the track
            pin.style.left = targetLeft + 'px';
            pin.style.top = targetTop + 'px';
            pin.hidden = nowMs >= tEnd || nowMs < t0;

            const dotFirst = stopDoms[0].querySelector('.stop-dot');
            const coordsFirst = getRelativeOffset(dotFirst, routeContainer);
            const firstY = coordsFirst.top + dotFirst.offsetHeight / 2;

            const dotLast = stopDoms[stopDoms.length - 1].querySelector('.stop-dot');
            const coordsLast = getRelativeOffset(dotLast, routeContainer);
            const lastY = coordsLast.top + dotLast.offsetHeight / 2;

            const totalHeight = Math.max(0, lastY - firstY);

            // Tram & bus: the vehicle's nose sits exactly on the travelled point,
            // it slides into view at the first stop and fades out at the terminus.
            const isVehicleSprite = marker.classList.contains('tram-mvb-marker') || marker.classList.contains('bus-mvb-marker');
            if (isVehicleSprite) {
                const bodyLen = marker.offsetHeight || 80;
                const front = Math.min(Math.max(targetTop, firstY + 12), lastY);
                const bodyTop = front - bodyLen;
                const clipTop = Math.max(0, (firstY - 8) - bodyTop);
                marker.style.transform = 'translate(-50%, -100%)';
                marker.style.top = front + 'px';
                marker.style.clipPath = `inset(${Math.min(clipTop, bodyLen)}px -40px 0 -40px)`;

                const lastIdx = stopTimes.length - 1;
                let opacity = 1;
                if (lastIdx > 0 && nowMs >= stopTimes[lastIdx]) {
                    opacity = 0;
                } else if (activeStopIdx === lastIdx - 1 && interpolationFraction > 0.55) {
                    opacity = Math.max(0.12, 1 - ((interpolationFraction - 0.55) / 0.45) * 0.88);
                }
                marker.style.opacity = opacity;
            } else {
                marker.style.transform = 'translate(-50%, -50%)';
                marker.style.clipPath = '';
                marker.style.opacity = '';
                marker.style.top = targetTop + 'px';
            }

            const bgLine = routeContainer.querySelector('.journey-route-bg-line');
            if (bgLine) {
                bgLine.style.top = firstY + 'px';
                bgLine.style.height = totalHeight + 'px';
            }

            const progressBar = routeContainer.querySelector('.journey-route-progress');
            if (progressBar) {
                progressBar.style.top = firstY + 'px';
                progressBar.style.height = Math.max(0, targetTop - firstY) + 'px';
            }

            // Dynamically construct a gradient based on the lineColor of each stop
            const gradientParts = [];
            // Colour per stop = the colour the stop dot uses (respects line changes "Linienwechsel")
            const stopColors = [];
            const stopPcts = [];
            data.stops.forEach((stop, idx) => {
                const dot = stopDoms[idx].querySelector('.stop-dot');
                const coords = getRelativeOffset(dot, routeContainer);
                const y = coords.top + dot.offsetHeight / 2;
                stopPcts.push(totalHeight > 0 ? ((y - firstY) / totalHeight) * 100 : 0);
                const domColor = (stopDoms[idx].style.getPropertyValue('--timeline-color') || '').trim();
                stopColors.push(domColor || stop.lineColor || data.lineColor || 'var(--primary)');
            });
            stopColors.forEach((color, idx) => {
                const pct = stopPcts[idx];
                if (idx === 0) gradientParts.push(`${color} 0%`);
                gradientParts.push(`${color} ${pct}%`);
                const nextColor = stopColors[idx + 1];
                if (nextColor && nextColor !== color) {
                    // Smooth colour blend between the two stops instead of a hard cut
                    const seg = stopPcts[idx + 1] - pct;
                    gradientParts.push(`${color} ${pct + seg * 0.15}%`);
                    gradientParts.push(`${nextColor} ${pct + seg * 0.85}%`);
                }
            });
            const gradientStr = `linear-gradient(to bottom, ${gradientParts.join(', ')})`;

            if (bgLine) {
                bgLine.style.background = gradientStr;
                bgLine.style.backgroundSize = `100% ${totalHeight}px`;
                bgLine.style.backgroundPosition = 'top left';
            }
            routeContainer.style.setProperty('--track-top', firstY + 'px');
            routeContainer.style.setProperty('--track-progress', Math.max(0, targetTop - firstY) + 'px');
            routeContainer.style.setProperty('--track-glow', stopDoms[activeStopIdx].style.getPropertyValue('--timeline-color') || data.lineColor || 'var(--primary)');

            if (progressBar) {
                progressBar.style.background = gradientStr;
                progressBar.style.backgroundSize = `100% ${totalHeight}px`;
                progressBar.style.backgroundPosition = 'top left';
                const activeColor = stopColors[activeStopIdx] || data.lineColor || 'var(--primary)';
                progressBar.style.boxShadow = `0 0 6px ${activeColor}`;
            }

            // The vehicle moves slowly, so ~4 updates per second are plenty (CSS transitions smooth the motion)
            routeContainer._animationFrameId = setTimeout(() => requestAnimationFrame(updatePosition), 250);
        }

        updatePosition();
    }

    function getLineColor(lineStr) {
        if (!lineStr) return 'var(--primary)';
        const clean = lineStr.replace('Linie', '').replace('Line', '').replace('Bus', '').replace('Str', '').replace('Tram', '').replace('Nachtbus', '').trim();
        return JS_LINE_COLORS[clean] || 'var(--primary)';
    }

    function getFormattedDateForOffset(baseDateStr, dayOffset = 0) {
        if (!baseDateStr) {
            const now = new Date();
            now.setDate(now.getDate() + dayOffset);
            const daysShort = ['So.', 'Mo.', 'Di.', 'Mi.', 'Do.', 'Fr.', 'Sa.'];
            return `${daysShort[now.getDay()]} ${String(now.getDate()).padStart(2, '0')}.${String(now.getMonth() + 1).padStart(2, '0')}.${now.getFullYear()}`;
        }
        try {
            let yr, mo, dy;
            if (baseDateStr.length === 8) {
                yr = parseInt(baseDateStr.substring(0, 4), 10);
                mo = parseInt(baseDateStr.substring(4, 6), 10) - 1;
                dy = parseInt(baseDateStr.substring(6, 8), 10);
            } else if (baseDateStr.includes('-')) {
                const parts = baseDateStr.split('-');
                yr = parseInt(parts[0], 10);
                mo = parseInt(parts[1], 10) - 1;
                dy = parseInt(parts[2], 10);
            } else {
                const now = new Date();
                now.setDate(now.getDate() + dayOffset);
                const daysShort = ['So.', 'Mo.', 'Di.', 'Mi.', 'Do.', 'Fr.', 'Sa.'];
                return `${daysShort[now.getDay()]} ${String(now.getDate()).padStart(2, '0')}.${String(now.getMonth() + 1).padStart(2, '0')}.${now.getFullYear()}`;
            }
            const d = new Date(yr, mo, dy);
            d.setDate(d.getDate() + dayOffset);
            const daysShort = ['So.', 'Mo.', 'Di.', 'Mi.', 'Do.', 'Fr.', 'Sa.'];
            const dayName = daysShort[d.getDay()];
            const dayFormatted = String(d.getDate()).padStart(2, '0');
            const monthFormatted = String(d.getMonth() + 1).padStart(2, '0');
            return `${dayName} ${dayFormatted}.${monthFormatted}.${d.getFullYear()}`;
        } catch (e) {
            return '';
        }
    }

    function formatRequestStopHtml(note, stopName, operatorName, lineName) {
        const opLower = (operatorName || 'MVB').toLowerCase();
        const lineLower = (lineName || '').toLowerCase();
        const isMvb = opLower.includes('mvb') || opLower.includes('magdeburg') || lineLower.startsWith('str') || lineLower.startsWith('tram') || lineLower.startsWith('n');

        // For MVB (or any city line), passenger demand stops do NOT require phone booking/registration
        if (isMvb || !note || note === 'Halt bei Bedarf' || (!note.includes('039') && !note.includes('Tel') && !note.includes('tel'))) {
            return `
                <div class="stop-request-badge simple">
                    <span>🙋</span>
                    <span>Halt bei Bedarf</span>
                </div>
            `;
        }

        let text = note;
        // Clean stop name in parens from end
        text = text.replace(/\s*\([^)]*\)\s*$/, '').trim();

        // Extract phone number (only for regional carriers)
        const phoneMatch = text.match(/(?:Tel\.?:?\s*)?(\+?49[0-9\s/-]{6,}|0[1-9][0-9\s/-]{6,})/i);
        let phoneNumber = null;
        let cleanPhone = null;
        if (phoneMatch) {
            phoneNumber = phoneMatch[1].trim();
            cleanPhone = phoneNumber.replace(/[\s/-]/g, '');
        }

        if (!cleanPhone) {
            return `
                <div class="stop-request-badge simple">
                    <span>🙋</span>
                    <span>Halt bei Bedarf</span>
                </div>
            `;
        }

        // Extract booking deadline notice
        let advanceNotice = 'Bis 1 Std. vor Fahrtbeginn';
        if (/bis\s*30\s*min/i.test(text)) {
            advanceNotice = 'Bis 30 Min. vor Abfahrt';
        } else if (/bis\s*1\s*(?:h|std)/i.test(text)) {
            advanceNotice = 'Bis 1 Std. vor Abfahrt';
        } else if (/bis\s*2\s*std/i.test(text)) {
            advanceNotice = 'Bis 2 Std. vor Abfahrt';
        }

        let earlyNotice = '';
        if (/vor\s*8:?00|19-8\s*uhr|am\s*vortag/i.test(text)) {
            earlyNotice = 'Fahrten vor 8:00 Uhr: Vorabend bis 18:00 Uhr anmelden';
        }

        return `
            <div class="request-stop-card">
                <div class="request-stop-header">
                    <span class="req-icon">🙋</span>
                    <span class="req-title">Regionaler Rufbus</span>
                </div>
                <div class="request-stop-body">
                    <div class="req-row">
                        <span class="req-label">⏱️ Voranmeldung:</span>
                        <span class="req-val">${advanceNotice}</span>
                    </div>
                    <div class="req-row">
                        <span class="req-label">📞 Rufbus:</span>
                        <a href="tel:${cleanPhone}" class="req-phone-btn" onclick="event.stopPropagation();">
                            <span>📞 ${phoneNumber}</span>
                        </a>
                    </div>
                    ${earlyNotice ? `
                    <div class="req-row req-hint">
                        <span>🌙 ${earlyNotice}</span>
                    </div>` : ''}
                </div>
            </div>
        `;
    }

    function renderStopsTimelineHTML(data, routeContainer, messagesContainer, animate = true) {
        routeContainer.innerHTML = '';
        messagesContainer.innerHTML = '';

        if (data.isSEV || data.type === 'sev' || data.sev_info) {
            const sevText = data.sev_info || 'Schienenersatzverkehr';
            const sevDiv = document.createElement('div');
            sevDiv.className = 'alert-card glass-card sev-info-banner';
            sevDiv.style.borderLeft = '3px solid #FF6F00';
            sevDiv.style.background = 'rgba(255, 111, 0, 0.12)';
            sevDiv.style.padding = '8px 12px';
            sevDiv.style.marginBottom = '12px';
            sevDiv.style.borderRadius = 'var(--radius-sm)';
            sevDiv.innerHTML = `
                <div style="font-size:var(--font-size-sm); display:flex; gap:6px; align-items:center; font-weight:700; color:#FF6F00;">
                    <span>🚌</span>
                    <span>${sevText}</span>
                </div>
            `;
            messagesContainer.appendChild(sevDiv);
        }

        if (data.isDiverted || data.diversion) {
            const divObj = data.diversion || {};
            const divBanner = document.createElement('div');
            divBanner.className = 'alert-card glass-card diversion-info-banner';
            
            const title = divObj.title || 'Umleitung im Liniennetz';
            const desc = divObj.text || 'Wegen einer Streckensperrung fährt diese Linie einen geänderten Linienweg.';
            const cancelledStops = divObj.cancelledStops || data.cancelledStops || [];
            const replacement = divObj.replacement || '';
            
            divBanner.innerHTML = `
                <div class="diversion-banner-header">
                    <span class="diversion-banner-icon">⚠️</span>
                    <span class="diversion-banner-title">${title}</span>
                </div>
                <div class="diversion-banner-desc">
                    ${desc}
                </div>
                ${cancelledStops && cancelledStops.length > 0 ? `
                <div class="diversion-banner-cancelled">
                    <strong>❌ Entfallende Haltestellen:</strong> ${cancelledStops.join(', ')}
                </div>` : ''}
                ${replacement ? `
                <div class="diversion-banner-replacement">
                    <strong>🚌 Ersatzverkehr:</strong> ${replacement}
                </div>` : ''}
            `;
            messagesContainer.appendChild(divBanner);
        }

        if (data.messages && data.messages.length > 0) {
            data.messages.forEach(msg => {
                if (data.sev_info && msg.text && msg.text.includes(data.sev_info)) return;
                const alertDiv = document.createElement('div');
                alertDiv.className = `alert-card glass-card ${msg.warning ? 'critical' : ''}`;
                alertDiv.style.borderLeftWidth = '3px';
                alertDiv.style.padding = '8px 12px';
                alertDiv.style.marginBottom = '12px';
                alertDiv.innerHTML = `
                    <div style="font-size:var(--font-size-sm); display:flex; gap:6px; align-items:center; font-weight:600;">
                        <span>${msg.warning ? '⚠️' : 'ℹ️'}</span>
                        <span>${msg.text}</span>
                    </div>
                `;
                messagesContainer.appendChild(alertDiv);
            });
        }

        const stops = data.stops;
        if (!stops || !stops.length) {
            routeContainer.innerHTML = '<p style="color:var(--text-secondary); text-align:center; padding:12px;">Kein Verlauf verfügbar.</p>';
            return;
        }

        const timelineWrapper = document.createElement('div');
        timelineWrapper.className = `journey-route ${animate ? 'animated' : 'no-animation'}`;
        timelineWrapper.setAttribute('role', 'region');
        timelineWrapper.setAttribute('aria-label', `Fahrverlauf Linie ${data.line}`);
        
        let currentLineColor = data.lineColor || 'var(--primary)';
        timelineWrapper.style.setProperty('--timeline-color', currentLineColor);

        const bgLineEl = document.createElement('div');
        bgLineEl.className = 'journey-route-bg-line';
        timelineWrapper.appendChild(bgLineEl);

        const progressEl = document.createElement('div');
        progressEl.className = 'journey-route-progress';
        timelineWrapper.appendChild(progressEl);

        let currentDayOffset = 0;

        stops.forEach((stop, idx) => {
            const stopOffset = stop.day_offset || 0;
            let isDayChange = false;

            if (idx > 0) {
                const prevStop = stops[idx - 1];
                const prevTime = prevStop.depTime || prevStop.arrTime || prevStop.time;
                const currTime = stop.depTime || stop.arrTime || stop.time;

                if (stopOffset > currentDayOffset || (currTime && prevTime && currTime < prevTime && stopOffset === currentDayOffset)) {
                    isDayChange = true;
                    if (stopOffset <= currentDayOffset) {
                        currentDayOffset = currentDayOffset + 1;
                    } else {
                        currentDayOffset = stopOffset;
                    }
                }
            } else {
                currentDayOffset = stopOffset;
            }

            if (isDayChange) {
                const dayDivider = document.createElement('div');
                dayDivider.className = 'day-change-divider';
                const formattedDate = getFormattedDateForOffset(data.date, currentDayOffset);
                dayDivider.innerHTML = `
                    <div class="day-change-badge">
                        📅 ${formattedDate ? formattedDate : `Neuer Tag (+${currentDayOffset} Tag${currentDayOffset > 1 ? 'e' : ''})`}
                    </div>
                `;
                timelineWrapper.appendChild(dayDivider);
            }

            // Update line color if there is a line transition on this stop or a valid non-generic stop line color
            if (stop.transitionLine) {
                const newColor = getLineColor(stop.transitionLine);
                currentLineColor = newColor !== 'var(--primary)' ? newColor : (data.transitionColor || currentLineColor);
            } else if (stop.lineColor && stop.lineColor !== '#8E8E93' && stop.lineColor !== '#5F7D95') {
                currentLineColor = stop.lineColor;
            }

            const stopEl = document.createElement('div');
            stopEl.className = 'journey-stop';
            if (idx === 0) stopEl.classList.add('first-stop');
            if (idx === stops.length - 1) stopEl.classList.add('last-stop');
            stopEl.style.setProperty('--i', idx);
            stopEl.style.setProperty('--timeline-color', currentLineColor);

            const nextStop = stops[idx + 1];
            const connectsToDiversion = nextStop && (stop.isDiversion || nextStop.isDiversion);
            if (stop.isDiversion) {
                stopEl.classList.add('diversion-stop');
            }
            if (connectsToDiversion) {
                stopEl.classList.add('diversion-connector');
            }

            const timeArea = document.createElement('div');
            timeArea.className = 'stop-time-area';
            
            const hasArr = stop.arrTime;
            const hasDep = stop.depTime;
            
            if (hasArr && hasDep && stop.arrTime !== stop.depTime) {
                let arrDelayHtml = '';
                if (stop.arrDelay !== null && stop.arrDelay !== undefined && !stop.cancelled) {
                    if (stop.arrDelay > 0) arrDelayHtml = `<span class="stop-delay positive" style="font-size: 8px;">+${stop.arrDelay}</span>`;
                    else if (stop.arrDelay < 0) arrDelayHtml = `<span class="stop-delay early" style="font-size: 8px;">${stop.arrDelay}</span>`;
                    else arrDelayHtml = `<span class="stop-delay on-time" style="font-size: 8px;">pünktlich</span>`;
                }
                
                let depDelayHtml = '';
                if (stop.depDelay !== null && stop.depDelay !== undefined && !stop.cancelled) {
                    if (stop.depDelay > 0) depDelayHtml = `<span class="stop-delay positive" style="font-size: 8px;">+${stop.depDelay}</span>`;
                    else if (stop.depDelay < 0) depDelayHtml = `<span class="stop-delay early" style="font-size: 8px;">${stop.depDelay}</span>`;
                    else depDelayHtml = `<span class="stop-delay on-time" style="font-size: 8px;">pünktlich</span>`;
                }
                
                timeArea.innerHTML = `
                    <div style="display:flex; flex-direction:column; align-items:flex-end; line-height: 1.1; margin-bottom: 4px;">
                        <span class="stop-time" style="font-size: 11px; opacity: 0.85;">${stop.arrTime}</span>
                        ${arrDelayHtml}
                    </div>
                    <div style="display:flex; flex-direction:column; align-items:flex-end; line-height: 1.1;">
                        <span class="stop-time">${stop.depTime}</span>
                        ${depDelayHtml}
                    </div>
                `;
            } else {
                const displayTime = stop.depTime || stop.arrTime || stop.time || "00:00";
                const displayDelay = stop.depDelay !== null ? stop.depDelay : stop.arrDelay;
                
                let delayHtml = '';
                if (displayDelay !== null && displayDelay !== undefined && !stop.cancelled) {
                    if (displayDelay > 0) {
                        delayHtml = `<span class="stop-delay positive">+${displayDelay}</span>`;
                    } else if (displayDelay < 0) {
                        delayHtml = `<span class="stop-delay early">${displayDelay}</span>`;
                    } else {
                        delayHtml = `<span class="stop-delay on-time">pünktlich</span>`;
                    }
                }
                
                timeArea.innerHTML = `
                    <div class="stop-time">${displayTime}</div>
                    ${delayHtml}
                `;
            }
            stopEl.appendChild(timeArea);

            const dotArea = document.createElement('div');
            dotArea.className = 'stop-dot-area';
            
            const dot = document.createElement('div');
            dot.className = 'stop-dot';
            dot.style.setProperty('--timeline-color', currentLineColor);
            if (stop.isDiversion) {
                dot.classList.add('diversion');
            }
            if (stop.cancelled) {
                dot.classList.add('cancelled');
            } else if (stop.isVehicleHere) {
                dot.classList.add('current');
            } else if (stop.passed) {
                dot.classList.add('passed');
            } else {
                dot.classList.add('future');
            }
            dotArea.appendChild(dot);
            stopEl.appendChild(dotArea);

            const platformBadge = stop.platform 
                ? `<span class="stop-platform-badge">${formatPlatform(stop.platform)}</span>`
                : '';
            
            const infoEl = document.createElement('div');
            infoEl.className = 'stop-info';
            
            const nameEl = document.createElement('div');
            nameEl.className = 'stop-name';
            nameEl.textContent = stop.name.replace('Magdeburg, ', '');
            if (stop.cancelled) nameEl.classList.add('cancelled');
            else if (stop.passed) nameEl.classList.add('passed');
            infoEl.appendChild(nameEl);

            if (stop.isDiversion) {
                const divTag = document.createElement('div');
                divTag.className = 'stop-diversion-tag';
                divTag.innerHTML = '<span>⚠️ Umleitungsstrecke</span>';
                infoEl.appendChild(divTag);
            }

            if (stop.transitionLine) {
                const badgeEl = document.createElement('div');
                badgeEl.className = 'stop-transition-badge';
                badgeEl.style.fontSize = '11px';
                badgeEl.style.fontWeight = '700';
                badgeEl.style.color = 'var(--text-primary)';
                badgeEl.style.background = 'rgba(255, 255, 255, 0.08)';
                badgeEl.style.backdropFilter = 'blur(8px)';
                badgeEl.style.borderLeft = `4px solid ${data.transitionColor || currentLineColor || 'var(--primary)'}`;
                badgeEl.style.padding = '4px 10px';
                badgeEl.style.marginTop = '6px';
                badgeEl.style.borderRadius = '4px';
                badgeEl.style.display = 'inline-flex';
                badgeEl.style.alignItems = 'center';
                badgeEl.style.gap = '6px';
                badgeEl.style.boxShadow = '0 2px 8px rgba(0,0,0,0.15)';
                const dirText = stop.transitionDirection ? ` in Richtung ${stop.transitionDirection}` : '';
                badgeEl.textContent = `🔄 Verkehrt ab hier als ${stop.transitionLine}${dirText}`;
                infoEl.appendChild(badgeEl);
            }

            if (stop.isRequestStop || stop.requestStopNote) {
                const reqWrapper = document.createElement('div');
                reqWrapper.innerHTML = formatRequestStopHtml(stop.requestStopNote, stop.name, data.operator, data.line);
                infoEl.appendChild(reqWrapper);
            }

            if (platformBadge) infoEl.innerHTML += platformBadge;
            stopEl.appendChild(infoEl);

            timelineWrapper.appendChild(stopEl);
        });

        routeContainer.appendChild(timelineWrapper);
        animateVehicleMarker(timelineWrapper, data.type, data);

        setTimeout(() => {
            const currentVehicleDot = routeContainer.querySelector('.stop-dot.current');
            if (currentVehicleDot) {
                currentVehicleDot.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
        }, 150);
    }

    function closeJourneyModal() {
        journeyModal.classList.add('closing');
        if (journeyDetailInterval) {
            clearInterval(journeyDetailInterval);
            journeyDetailInterval = null;
        }
        setTimeout(() => {
            journeyModal.hidden = true;
            journeyModal.classList.remove('closing');
        }, 380);
    }

    closeModalBtn.addEventListener('click', closeJourneyModal);
    journeyModal.addEventListener('click', (e) => {
        if (e.target === journeyModal) closeJourneyModal();
    });
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !journeyModal.hidden) closeJourneyModal();
    });

    window.addEventListener('resize', () => {
        if (!isDesktopLayout() && detailsContent.style.display === 'flex' && activeJourneyData) {
            detailsContent.style.display = 'none';
            detailsPlaceholder.style.display = 'flex';
            if (activeJourneyData.tripView) openTripView(activeJourneyData.conn, activeJourneyData.ctx);
            else openJourneyMobileModal(activeJourneyData);
        } else if (isDesktopLayout() && !journeyModal.hidden && activeJourneyData && appContainer.getAttribute('data-view') !== 'map') {
            closeJourneyModal();
            if (activeJourneyData.tripView) openTripView(activeJourneyData.conn, activeJourneyData.ctx);
            else openJourneyDesktopPanel(activeJourneyData);
        }
    });

    // -----------------------------------------------------------------------
    // Connections Search Submission
    // -----------------------------------------------------------------------
    // -----------------------------------------------------------------------
    // Quick Actions Bar Click Handlers
    // -----------------------------------------------------------------------
    actionButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            const action = btn.getAttribute('data-action');
            
            if (action === 'live-departures') {
                switchTab('departures');
                setPlanView('board');
                fetchDepartures();
                scrollToResults();
            } else if (action === 'alerts') {
                switchTab('alerts');
                window.scrollTo({ top: 0, behavior: 'smooth' });
            } else if (action === 'connections') {
                switchTab('connections');
                window.scrollTo({ top: 0, behavior: 'smooth' });
                setTimeout(() => {
                    if (destInput) destInput.focus();
                }, 100);
            } else if (action === 'tickets') {
                switchTab('tickets');
                window.scrollTo({ top: 0, behavior: 'smooth' });
            }
        });
    });

    // -----------------------------------------------------------------------
    // Disruptions & Verkehrsmelder Engine with Fixed Push Architecture
    // -----------------------------------------------------------------------
    let rawDisruptionsData = [];
    let currentDisruptionFilter = 'all';
    let currentDisruptionQuery = '';
    let knownDisruptionIds = new Set(JSON.parse(localStorage.getItem('knownDisruptions') || '[]'));
    // Push notifications are handled by push.js (real Web Push via the backend)
    const pushEnabled = false;

    if (refreshAlertsBtn) {
        refreshAlertsBtn.addEventListener('click', () => {
            fetchDisruptions(false);
            showToast('Verkehrsmelder aktualisiert', 'info');
        });
    }

    // Search and Category Chips
    if (alertsSearchInput) {
        alertsSearchInput.addEventListener('input', (e) => {
            currentDisruptionQuery = (e.target.value || '').trim().toLowerCase();
            if (clearAlertsSearch) clearAlertsSearch.hidden = !currentDisruptionQuery;
            applyDisruptionsFilter();
        });
    }

    if (clearAlertsSearch) {
        clearAlertsSearch.addEventListener('click', () => {
            if (alertsSearchInput) alertsSearchInput.value = '';
            currentDisruptionQuery = '';
            clearAlertsSearch.hidden = true;
            applyDisruptionsFilter();
        });
    }

    alertChipBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            alertChipBtns.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            currentDisruptionFilter = btn.getAttribute('data-filter') || 'all';
            applyDisruptionsFilter();
        });
    });

    // ---------- what an alert is about (shared by counts, filter and cards) ----------
    // SEV only when it is really offered – "kein SEV", "SEV ist nicht möglich", "ohne Ersatzverkehr" … are not SEV
    const SEV_RX = /\bSEV\b|schienenersatzverkehr|ersatzverkehr|ersatzbus/i;
    const SEV_NEG_RX = /\b(kein|keine|keinen|keiner|ohne|nicht|kann\s+nicht|entfällt|entfallen|leider\s+nicht|unmöglich)\b/i;
    function mentionsSev(alert) {
        const text = `${alert.title || ''}. ${alert.desc || ''}`;
        // judged per clause: "Es fährt ein SEV, Haltestelle X wird nicht bedient" is SEV; "ein SEV ist nicht möglich" is not
        const clauses = text.split(/[,;:.!?\n]+/);
        return clauses.some(c => SEV_RX.test(c) && !SEV_NEG_RX.test(c))
            || lineNums(alert).some(l => !/^N/i.test(l) && +l.replace(/\D/g, '') >= 40 && +l.replace(/\D/g, '') <= 49);
    }
    const lineNums = (a) => (a.lines || []).map(l => String(l).replace(/^(Linie|Line|Bus|Str|Tram|SEV)\s*/i, '').trim()).filter(Boolean);
    function classifyAlert(a) {
        if (a._cls) return a._cls;
        const text = `${a.title || ''} ${a.desc || ''}`.toLowerCase();
        const nums = lineNums(a);
        const num = (l) => parseInt(l.replace(/\D/g, ''), 10);
        const tram = nums.some(l => !/^N/i.test(l) && num(l) >= 1 && num(l) <= 13) || /straßenbahn|\btram\b/.test(text);
        const sev = mentionsSev(a);
        const bus = sev || nums.some(l => /^N/i.test(l) || num(l) >= 40) || /\bbus(se|linie)?\b|buslinie/.test(text);
        const crit = !!a.critical || /sperrung|gesperrt|ausfall|fällt aus|fallen aus|eingestellt/.test(text);
        a._cls = { tram, bus, sev, crit, nums };
        return a._cls;
    }
    // a specific label for the reason (title wins over body)
    const REASONS = [
        [/weihnachtsmarkt/i, '🎄 Weihnachtsmarkt'], [/stadtlauf|marathon|\blauf\b/i, '🏃 Lauf-Veranstaltung'], [/demonstration|\bdemo\b|versammlung/i, '📢 Demonstration'],
        [/heimspiel|fußballspiel|fussballspiel/i, '⚽ Fußballspiel'], [/konzert|festival|\bfest\b|umzug|karneval|veranstaltung/i, '🎉 Veranstaltung'],
        [/technik|technisch|fahrzeugmangel|fahrzeugausfall|werkstatt/i, '⚙️ Technische Störung'],
        [/verkehrsunfall|\bunfalls?\b|kollision|zusammensto/i, '💥 Unfall'], [/polizei|feuerwehr|notarzt|rettungs|personenschaden|bombenentschärfung|evakuierung/i, '🚨 Einsatz'],
        [/gleisbau|gleisarbeit|bauarbeit|baustelle|straßenbau|sanierung|kanalarbeit|bauma/i, '🚧 Bauarbeiten'],
        [/technik|technisch|fahrleitung|weichenstörung|signalstörung|stromausfall|fahrzeugstörung|fahrzeugmangel|fahrzeugausfall|werkstatt|defekt|havarie|rohrbruch/i, '⚙️ Technische Störung'],
        [/unwetter|sturm|glätte|schnee|hochwasser|umgestürzte|\bbaum\b/i, '🌧️ Unwetter'], [/umleitung|umgeleitet/i, '↪️ Umleitung'],
    ];
    function reasonLabel(a) {
        for (const src of [a.title || '', a.desc || '']) for (const [rx, label] of REASONS) if (rx.test(src)) return label;
        return '';
    }
    // "vom 10. Dezember bis 13. Dezember", "10.12. bis 13.12.2026", "ab 10.12." → "10.12. – 13.12.2026"
    const MONTHS = { januar: 1, februar: 2, märz: 3, maerz: 3, april: 4, mai: 5, juni: 6, juli: 7, august: 8, september: 9, oktober: 10, november: 11, dezember: 12 };
    function alertDateRange(a) {
        const text = `${a.title || ''} ${a.desc || ''}`;
        const D = String.raw`(\d{1,2})\.\s*(?:(\d{1,2})\.|(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember))\s*(\d{4})?`;
        const fmt = (m, o) => {
            const day = String(m[o]).padStart(2, '0');
            const mon = m[o + 1] ? String(m[o + 1]).padStart(2, '0') : String(MONTHS[String(m[o + 2]).toLowerCase()]).padStart(2, '0');
            return `${day}.${mon}.${m[o + 3] || ''}`;
        };
        let m = new RegExp(`${D}\\s*(?:bis|–|-|und)\\s*(?:zum\\s+|einschließlich\\s+)?${D}`, 'i').exec(text);
        if (m) {
            const year = m[8] || m[4] || String(new Date().getFullYear());
            return `${fmt(m, 1).replace(/\.\d{4}$/, '.')} – ${fmt(m, 5).replace(/\.$/, '.') .replace(/\.\d{4}$/, '.')}${year}`;
        }
        m = new RegExp(`\\b(?:ab|seit)\\s+(?:dem\\s+|Montag,?\\s+|Dienstag,?\\s+|Mittwoch,?\\s+|Donnerstag,?\\s+|Freitag,?\\s+|Samstag,?\\s+|Sonntag,?\\s+)?${D}`, 'i').exec(text);
        if (m) return `ab ${fmt(m, 1)}`;
        return '';
    }
    function myLines() { return window.MVBPush && window.MVBPush.myLines ? window.MVBPush.myLines() : []; }
    function isMine(a, mine) {
        if (!mine.length) return false;
        const nums = classifyAlert(a).nums.map(n => n.toUpperCase());
        return mine.some(m => nums.includes(String(m).toUpperCase()));
    }

    function updateCategoryCounts(alerts) {
        let tramC = 0, busC = 0, critC = 0, mineC = 0;
        const mine = myLines();
        alerts.forEach(a => {
            const c = classifyAlert(a);
            if (c.tram) tramC++;
            if (c.bus) busC++;
            if (c.crit) critC++;
            if (isMine(a, mine)) mineC++;
        });
        if (countAll) countAll.textContent = alerts.length;
        if (countTram) countTram.textContent = tramC;
        if (countBus) countBus.textContent = busC;
        if (countCritical) countCritical.textContent = critC;
        const chip = document.getElementById('chipMine');
        if (chip) {
            chip.hidden = !mine.length;
            document.getElementById('countMine').textContent = mineC;
            if (chip.hidden && currentDisruptionFilter === 'mine') {
                currentDisruptionFilter = 'all';
                alertChipBtns.forEach(b => b.classList.toggle('active', b.getAttribute('data-filter') === 'all'));
            }
        }
    }
    document.addEventListener('mvbpush:lines', () => { updateCategoryCounts(rawDisruptionsData); applyDisruptionsFilter(); });

    function updateHeroNetStatus(alerts) {
        const dot = document.getElementById('heroNetDot');
        const txt = document.getElementById('heroNetText');
        if (!dot || !txt) return;
        if (!alerts.length) {
            dot.className = 'status-indicator-dot';
            txt.textContent = 'Freie Fahrt im MVB-Netz';
            return;
        }
        const hasCritical = alerts.some(a => a.critical);
        dot.className = hasCritical ? 'status-indicator-dot danger' : 'status-indicator-dot warning';
        txt.textContent = `${alerts.length} ${alerts.length === 1 ? 'Meldung' : 'Meldungen'} im Netz`;
    }

    function updateHubStatus(alerts) {
        updateHeroNetStatus(alerts);
        const now = new Date();
        const timeStr = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')} Uhr`;
        if (alertsStatusSubtitle) alertsStatusSubtitle.textContent = `Stand: Heute, ${timeStr}`;

        if (!alerts.length) {
            if (alertsStatusTitle) alertsStatusTitle.textContent = 'Freie Fahrt im gesamten Netz';
            if (statusIndicatorDot) {
                statusIndicatorDot.className = 'status-indicator-dot';
            }
            return;
        }

        const hasCritical = alerts.some(a => a.critical);
        const sevCount = alerts.filter(a => classifyAlert(a).sev).length;
        
        let statusSummary = `${alerts.length} ${alerts.length === 1 ? 'Meldung' : 'Meldungen'} im MVB-Netz`;
        if (sevCount > 0) {
            statusSummary += ` (${sevCount}x SEV)`;
        }

        if (alertsStatusTitle) alertsStatusTitle.textContent = statusSummary;
        if (statusIndicatorDot) {
            statusIndicatorDot.className = hasCritical ? 'status-indicator-dot danger' : 'status-indicator-dot warning';
        }
    }

    // geometry of each alert (closed streets, detours, pin) from the live map's data
    let disrGeo = {};
    let disrGeoAt = 0;
    async function loadDisruptionGeo() {
        if (Date.now() - disrGeoAt < 60000) return;
        try {
            const r = await fetch(`${API_BASE}/disruptions/map`);
            const j = await r.json();
            disrGeo = {};
            (j.items || []).forEach(it => { if (it.id) disrGeo[it.id] = it; });
            disrGeoAt = Date.now();
            document.querySelectorAll('.alert-card[data-id]').forEach(card => fillAlertMap(card));
        } catch (e) { /* the cards work without maps */ }
    }
    const geoPoints = (g) => {
        const pts = [];
        Object.values(g.closed || {}).forEach(runs => runs.forEach(run => run.forEach(p => pts.push(p))));
        Object.values(g.detour || {}).forEach(runs => runs.forEach(run => run.forEach(p => pts.push(p))));
        (g.pins || []).forEach(p => pts.push([p.lat, p.lon]));
        return pts;
    };
    function geoLabel(g) {
        const streets = Object.keys(g.closed || {});
        if (streets.length) return streets.slice(0, 2).join(', ');
        if ((g.pins || [])[0] && g.pins[0].label) return g.pins[0].label;
        if ((g.stops || []).length) return g.stops.slice(0, 2).map(s => (Array.isArray(s) ? s[0] : s.name || s)).join(', ');
        return 'Betroffener Bereich';
    }
    let miniObserver = null;
    function fillAlertMap(card) {
        const g = disrGeo[card.dataset.id];
        const box = card.querySelector('.ac-map');
        if (!box || box.dataset.ready) return;
        if (!g || g.done || !geoPoints(g).length) return;
        box.dataset.ready = '1';
        box.hidden = false;
        card.classList.add('has-map');
        box.querySelector('.ac-map-label').textContent = geoLabel(g);
        const el = box.querySelector('.ac-map-canvas');
        if (!miniObserver) miniObserver = new IntersectionObserver((entries) => entries.forEach(en => {
            if (!en.isIntersecting) return;
            miniObserver.unobserve(en.target);
            drawMiniMap(en.target, disrGeo[en.target.dataset.id]);
        }), { rootMargin: '200px' });
        el.dataset.id = card.dataset.id;
        miniObserver.observe(el);
    }
    async function drawMiniMap(el, g) {
        if (!g || !window.LiveMap || !window.LiveMap.loadLeaflet) return;
        let L;
        try { L = await window.LiveMap.loadLeaflet(); } catch (e) { return; }
        if (el._map) { el._map.remove(); el._map = null; }
        const dark = document.getElementById('app').classList.contains('theme-dark');
        const m = L.map(el, { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false,
            boxZoom: false, keyboard: false, touchZoom: false, tap: false, zoomSnap: 0.25 });
        el._map = m;
        const style = dark ? 'Dark' : 'Light';
        L.tileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${style}_Gray_Base/MapServer/tile/{z}/{y}/{x}`, { maxNativeZoom: 16, maxZoom: 19 }).addTo(m);
        L.tileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${style}_Gray_Reference/MapServer/tile/{z}/{y}/{x}`, { maxNativeZoom: 16, maxZoom: 19, opacity: 0.8 }).addTo(m);
        Object.values(g.detour || {}).forEach(runs => runs.forEach(run => {
            L.polyline(run, { color: dark ? '#0b0b10' : '#fff', weight: 7, opacity: 0.9 }).addTo(m);
            L.polyline(run, { color: '#8b5cf6', weight: 4, dashArray: '8 7', opacity: 0.95 }).addTo(m);
        }));
        Object.values(g.closed || {}).forEach(runs => runs.forEach(run => {
            L.polyline(run, { color: '#dc2626', weight: 14, opacity: 0.22, lineCap: 'round' }).addTo(m);
            L.polyline(run, { color: '#dc2626', weight: 5, opacity: 0.95, lineCap: 'round' }).addTo(m);
        }));
        (g.pins || []).forEach(p => L.marker([p.lat, p.lon], { icon: L.divIcon({ className: 'ac-pin', html: '<span>!</span>', iconSize: [26, 26], iconAnchor: [13, 24] }), interactive: false }).addTo(m));
        const pts = geoPoints(g);
        if (pts.length === 1) m.setView(pts[0], 16);
        else m.fitBounds(L.latLngBounds(pts), { padding: [22, 22], maxZoom: 17 });
    }
    function showOnLiveMap(id) {
        const g = disrGeo[id];
        switchTab('map');
        if (g && window.LiveMap && window.LiveMap.focusArea) window.LiveMap.focusArea(geoPoints(g));
    }

    function applyDisruptionsFilter() {
        if (!alertsList) return;
        alertsList.innerHTML = '';
        const mine = myLines();
        const filtered = rawDisruptionsData.filter(a => {
            const c = classifyAlert(a);
            const t = `${a.title} ${a.desc} ${(a.lines || []).join(' ')}`.toLowerCase();
            if (currentDisruptionQuery && !t.includes(currentDisruptionQuery)) return false;
            if (currentDisruptionFilter === 'tram') return c.tram;
            if (currentDisruptionFilter === 'bus') return c.bus;
            if (currentDisruptionFilter === 'critical') return c.crit;
            if (currentDisruptionFilter === 'mine') return isMine(a, mine);
            return true;
        });

        if (!filtered.length) {
            alertsList.innerHTML = rawDisruptionsData.length ? `
                <div class="alerts-empty glass-card"><span aria-hidden="true">🔍</span><p><strong>Keine passenden Meldungen</strong>
                Versuche andere Suchbegriffe oder wähle „Alle“.</p></div>` : `
                <div class="alerts-empty glass-card ok"><span aria-hidden="true">✅</span><p><strong>Freie Fahrt</strong>
                Im MVB-Netz gibt es gerade keine Meldungen.</p></div>`;
            return;
        }

        filtered.forEach((alert, idx) => {
            const c = classifyAlert(alert);
            const card = document.createElement('article');
            card.className = `alert-card${c.crit ? ' critical' : ''}${isMine(alert, mine) ? ' mine' : ''}`;
            card.setAttribute('role', 'listitem');
            if (alert.id) card.dataset.id = alert.id;
            card.style.setProperty('--i', idx);

            const linesHtml = c.nums.map(clean => {
                const digits = clean.replace(/\D/g, '');
                const isSevLine = !/^N/i.test(clean) && digits && +digits >= 40 && +digits <= 49;
                const color = JS_LINE_COLORS[clean] || JS_LINE_COLORS[digits] || (/^N/i.test(clean) ? '#1e3a8a' : '#64748b');
                const textClass = getLuminance(color) > 180 ? 'dark-text' : '';
                return `<span class="alert-line-badge ${textClass}${isSevLine ? ' sev-alert-badge' : ''}" style="background-color:${color}">${isSevLine ? 'SEV ' : ''}${escapeHtml(clean)}</span>`;
            }).join('');
            const reason = reasonLabel(alert);
            const range = alertDateRange(alert);
            const tags = [
                c.crit ? '<span class="ac-tag crit"><i aria-hidden="true"></i>Sperrung / Kritisch</span>' : '<span class="ac-tag warn"><i aria-hidden="true"></i>Einschränkung</span>',
                reason ? `<span class="ac-tag reason">${escapeHtml(reason)}</span>` : '',
                c.sev ? '<span class="ac-tag sev">🚌 Ersatzverkehr (SEV)</span>' : '',
                isMine(alert, mine) ? '<span class="ac-tag mine">★ Deine Linie</span>' : '',
            ].join('');

            card.innerHTML = `
                <div class="ac-body">
                    <h4 class="alert-title">${escapeHtml(alert.title)}</h4>
                    <div class="ac-tags">${tags}</div>
                    ${linesHtml ? `<div class="alert-lines">${linesHtml}</div>` : ''}
                    <p class="alert-description">${escapeHtml(alert.desc)}</p>
                </div>
                <div class="ac-map" hidden>
                    <div class="ac-map-head"><svg class="ico" aria-hidden="true"><use href="#i-pin"/></svg><span>Karte: <b class="ac-map-label"></b></span>
                        <button type="button" class="ac-map-open" data-act="map" title="Auf der Live-Karte zeigen"><svg class="ico" aria-hidden="true"><use href="#i-map"/></svg>Live-Karte</button></div>
                    <div class="ac-map-canvas" role="img" aria-label="Karte des betroffenen Bereichs"></div>
                </div>
                <footer class="ac-foot">
                    ${range ? `<span class="ac-meta"><svg class="ico" aria-hidden="true"><use href="#i-calendar"/></svg>${escapeHtml(range)}</span>` : ''}
                    <span class="ac-meta">Stand: ${escapeHtml(alert.time || 'aktuell')}</span>
                    <span class="ac-actions">
                        <button type="button" class="ac-btn" data-act="copy"><svg class="ico" aria-hidden="true"><use href="#i-copy"/></svg>Kopieren</button>
                        <button type="button" class="ac-btn" data-act="map"><svg class="ico" aria-hidden="true"><use href="#i-map"/></svg>Auf der Karte</button>
                    </span>
                </footer>`;

            card.addEventListener('click', (e) => {
                const b = e.target.closest('[data-act]');
                if (!b) return;
                if (b.dataset.act === 'copy') {
                    const textToCopy = `${alert.title}\n\n${alert.desc}\n(Quelle: MVB Verkehrsmelder / Magdeburg Mobil)`;
                    if (navigator.clipboard) navigator.clipboard.writeText(textToCopy).then(() => showToast('Meldung in Zwischenablage kopiert! 📋', 'success'));
                } else if (b.dataset.act === 'map') showOnLiveMap(alert.id);
            });
            alertsList.appendChild(card);
            fillAlertMap(card);
        });
        loadDisruptionGeo();
    }

    async function fetchDisruptions(silent = false) {
        if (!silent) {
            alertsLoading.hidden = false;
            alertsList.innerHTML = '';
        }

        try {
            const res = await fetch(`${API_BASE}/disruptions`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            if (!Array.isArray(data)) throw new Error('Ungültige Antwort');
            
            alertsLoading.hidden = true;
            rawDisruptionsData = data.filter(a => a.title && a.desc);
            disrGeoAt = 0;                                   // fresh list → fresh map geometry

            // Seed known IDs so we never alert on existing items
            rawDisruptionsData.forEach(item => {
                if (item.id) knownDisruptionIds.add(item.id);
            });
            localStorage.setItem('knownDisruptions', JSON.stringify(Array.from(knownDisruptionIds)));

            updateCategoryCounts(rawDisruptionsData);
            updateHubStatus(rawDisruptionsData);
            applyDisruptionsFilter();

            if (alertBadgeMobile) {
                alertBadgeMobile.textContent = rawDisruptionsData.length;
                alertBadgeMobile.hidden = rawDisruptionsData.length === 0;
            }
            if (headerAlertBadge) {
                headerAlertBadge.textContent = rawDisruptionsData.length;
                headerAlertBadge.hidden = rawDisruptionsData.length === 0;
            }
        } catch (err) {
            console.error('Meldungsfehler:', err);
            alertsLoading.hidden = true;
            const heroNetText = document.getElementById('heroNetText');
            if (heroNetText) heroNetText.textContent = 'Netzlage nicht verfügbar';
            if (!silent) {
                alertsList.innerHTML = '<div class="error-card glass-card">Meldungen konnten nicht geladen werden.</div>';
            }
        }
    }

    async function checkNewDisruptionsBackground() {
        try {
            const res = await fetch(`${API_BASE}/disruptions/check`);
            const data = await res.json();
            
            const fetchedIds = data.ids || [];
            if (!fetchedIds.length) return;

            // If knownDisruptionIds is empty (e.g. storage cleared), just seed it without spamming
            if (knownDisruptionIds.size === 0) {
                fetchedIds.forEach(id => knownDisruptionIds.add(id));
                localStorage.setItem('knownDisruptions', JSON.stringify(Array.from(knownDisruptionIds)));
                return;
            }

            // Check for truly brand-new IDs
            const brandNewIds = fetchedIds.filter(id => !knownDisruptionIds.has(id));

            if (brandNewIds.length > 0) {
                brandNewIds.forEach(id => knownDisruptionIds.add(id));
                localStorage.setItem('knownDisruptions', JSON.stringify(Array.from(knownDisruptionIds)));
                
                // Fetch full data silently to refresh view
                const fullRes = await fetch(`${API_BASE}/disruptions`);
                const fullData = await fullRes.json();
                
                rawDisruptionsData = fullData.filter(a => a.title && a.desc);
                updateCategoryCounts(rawDisruptionsData);
                updateHubStatus(rawDisruptionsData);
                applyDisruptionsFilter();

                if (alertBadgeMobile) {
                    alertBadgeMobile.textContent = rawDisruptionsData.length;
                    alertBadgeMobile.hidden = rawDisruptionsData.length === 0;
                }
                if (headerAlertBadge) {
                    headerAlertBadge.textContent = rawDisruptionsData.length;
                    headerAlertBadge.hidden = rawDisruptionsData.length === 0;
                }

                // In-page hint (the real push notification comes from the server via push.js)
                const newestAlert = rawDisruptionsData.find(a => brandNewIds.includes(a.id));
                if (currentTheme === 'wings') wingsAlert(newestAlert, brandNewIds.length);
                else showToast(`🚨 Neue Störung: ${newestAlert ? newestAlert.title : 'Neue Meldung'}`, 'critical');
            }
        } catch (err) {
            console.warn('Hintergrundcheck Fehler:', err);
        }
    }

    if (window.MVBPush) window.MVBPush.init({ apiBase: API_BASE, toast: showToast });
    fetchDisruptions();
    alertsInterval = setInterval(checkNewDisruptionsBackground, 45000);

    // Ticket card expandable headers accordion
    document.querySelectorAll('.ticket-card-header').forEach(header => {
        header.addEventListener('click', () => {
            const card = header.parentElement;
            const descBox = card.querySelector('.ticket-description-box');
            const icon = card.querySelector('.ticket-toggle-icon');
            const isHidden = descBox.hidden;
            
            descBox.hidden = !isHidden;
            icon.textContent = isHidden ? '−' : '+';
            
            header.setAttribute('aria-expanded', isHidden ? 'true' : 'false');
        });
        
        // Keydown support
        header.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                header.click();
            }
        });
    });

    // -----------------------------------------------------------------------
    // MVB Aktuelles & News Stream Engine (https://www.mvbnet.de/aktuelles/)
    // -----------------------------------------------------------------------
    let rawNewsData = [];
    let newsFetchedOnce = false;

    const newsFeedView = document.getElementById('newsFeedView');
    const newsReaderView = document.getElementById('newsReaderView');
    const newsList = document.getElementById('newsList');
    const newsLoading = document.getElementById('newsLoading');
    const newsEmpty = document.getElementById('newsEmpty');
    const refreshNewsBtn = document.getElementById('refreshNewsBtn');

    const newsReaderBackBtn = document.getElementById('newsReaderBackBtn');
    const newsReaderBottomBackBtn = document.getElementById('newsReaderBottomBackBtn');
    const newsReaderOriginalLink = document.getElementById('newsReaderOriginalLink');
    const newsReaderLoading = document.getElementById('newsReaderLoading');
    const newsReaderArticle = document.getElementById('newsReaderArticle');
    const newsReaderHeroMedia = document.getElementById('newsReaderHeroMedia');
    const newsReaderHeroImg = document.getElementById('newsReaderHeroImg');
    const newsReaderDate = document.getElementById('newsReaderDate');
    const newsReaderTitle = document.getElementById('newsReaderTitle');
    const newsReaderBody = document.getElementById('newsReaderBody');

    function closeNewsReader() {
        if (newsReaderView) newsReaderView.hidden = true;
        if (newsFeedView) newsFeedView.hidden = false;
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    if (newsReaderBackBtn) newsReaderBackBtn.addEventListener('click', closeNewsReader);
    if (newsReaderBottomBackBtn) newsReaderBottomBackBtn.addEventListener('click', closeNewsReader);

    // Keyboard navigation: Escape key closes article reader
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && newsReaderView && !newsReaderView.hidden) {
            closeNewsReader();
        }
    });

    async function openNewsArticle(item) {
        if (!newsReaderView || !newsFeedView) return;

        // Switch views
        newsFeedView.hidden = true;
        newsReaderView.hidden = false;
        window.scrollTo({ top: 0, behavior: 'smooth' });

        // Set initial header info
        if (newsReaderTitle) newsReaderTitle.textContent = item.title || 'Meldung';
        if (newsReaderDate) newsReaderDate.textContent = `📅 ${item.date || 'Aktuell'}`;
        if (newsReaderOriginalLink) newsReaderOriginalLink.href = item.link || 'https://www.mvbnet.de/aktuelles/';

        // Hero image
        if (item.image && newsReaderHeroImg && newsReaderHeroMedia) {
            newsReaderHeroImg.src = item.image;
            newsReaderHeroImg.alt = item.title || 'MVB Foto';
            newsReaderHeroMedia.hidden = false;
        } else if (newsReaderHeroMedia) {
            newsReaderHeroMedia.hidden = true;
        }

        // Show loading skeleton while fetching full text
        if (newsReaderLoading) newsReaderLoading.hidden = false;
        if (newsReaderBody) {
            newsReaderBody.innerHTML = item.teaser ? `<p><em>${escapeHtml(item.teaser)}</em></p>` : '';
        }

        try {
            let articleData = null;
            try {
                const resp = await fetch(`${API_BASE}/news/article?url=${encodeURIComponent(item.link)}&_=${Date.now()}`);
                if (resp.ok) {
                    articleData = await resp.json();
                }
            } catch (err) {
                const fallbackResp = await fetch(`/api/news/article?url=${encodeURIComponent(item.link)}&_=${Date.now()}`);
                if (fallbackResp.ok) {
                    articleData = await fallbackResp.json();
                }
            }

            if (articleData && articleData.content_html) {
                if (newsReaderBody) {
                    newsReaderBody.innerHTML = articleData.content_html;
                }
                if (articleData.image && newsReaderHeroImg && newsReaderHeroMedia) {
                    newsReaderHeroImg.src = articleData.image;
                    newsReaderHeroMedia.hidden = false;
                }
            } else if (item.teaser && newsReaderBody) {
                newsReaderBody.innerHTML = `<p>${escapeHtml(item.teaser)}</p><p>Vollständiger Text wird geladen...</p>`;
            }
        } catch (e) {
            console.warn('Error fetching full article content:', e);
            if (newsReaderBody && item.teaser) {
                newsReaderBody.innerHTML = `<p>${escapeHtml(item.teaser)}</p><p><a href="${escapeHtml(item.link)}" target="_blank" rel="noopener noreferrer">Auf mvbnet.de weiterlesen ↗</a></p>`;
            }
        } finally {
            if (newsReaderLoading) newsReaderLoading.hidden = true;
        }
    }

    async function fetchNews(forceRefresh = false) {
        if (newsFetchedOnce && !forceRefresh && rawNewsData.length > 0) {
            renderNewsFeed(rawNewsData);
            return;
        }

        if (newsLoading) newsLoading.hidden = false;
        if (newsList) newsList.style.display = 'none';
        if (newsEmpty) newsEmpty.hidden = true;

        try {
            let data = null;
            try {
                const resp = await fetch(`${API_BASE}/news?_=${Date.now()}`);
                if (resp.ok) {
                    data = await resp.json();
                }
            } catch (err) {
                const fallbackResp = await fetch(`/api/news?_=${Date.now()}`);
                if (fallbackResp.ok) {
                    data = await fallbackResp.json();
                }
            }

            if (data && Array.isArray(data) && data.length > 0) {
                rawNewsData = data;
            } else {
                throw new Error('No news returned');
            }

            newsFetchedOnce = true;
            renderNewsFeed(rawNewsData);
        } catch (e) {
            console.warn('Error fetching live MVB news, loading static backup:', e);
            rawNewsData = [
                {
                    id: "fb_1",
                    title: "Zum Schulbeginn: so fahren Bus und Bahn",
                    link: "https://www.mvbnet.de/zum-schulbeginn-so-fahren-bus-und-bahn/",
                    date: "13. August 2026",
                    image: "https://www.mvbnet.de//files/2026/08/230626_Olvenstedter8-846x400.jpg",
                    teaser: "Am 17. August beginnt das neue Schuljahr und einige Umleitungen werden beendet sein. Die MVB geben einen Überblick der Änderungen und Linienanpassungen.",
                    category: "Fahrplan & Verkehr"
                },
                {
                    id: "fb_2",
                    title: "„Malle“ und Fußball: An- und Abreise mit zusätzlichen Straßenbahnen",
                    link: "https://www.mvbnet.de/malle-und-fussball-an-und-abreise-mit-zusaetzlichen-strassenbahnen/",
                    date: "4. August 2026",
                    image: "https://www.mvbnet.de//files/2026/08/070822_1.FCM_MVB7-846x400.jpg",
                    teaser: "Am Samstag findet das Mega-Malle-Festival im Elbauenpark statt. Zur An- und Abreise verstärkt die MVB den Straßenbahntakt mit Sonderzügen.",
                    category: "Events & Freizeit"
                },
                {
                    id: "fb_3",
                    title: "Besondere Aussichten: Doppeldecker fährt bei CSD-Demonstration mit",
                    link: "https://www.mvbnet.de/besondere-aussichten-doppeldecker-faehrt-bei-csd-demonstration-mit-3/",
                    date: "4. August 2026",
                    image: "https://www.mvbnet.de//files/2024/08/CSD_Demo_MD_2022-7-846x400.jpg",
                    teaser: "Unter dem Motto „WÄHL Liebe“ setzt der CSD in Magdeburg ein Zeichen. Zum vierten Mal fährt der rote Doppeldeckerbus der MVB im Demonstrationszug mit.",
                    category: "Events & Freizeit"
                },
                {
                    id: "fb_4",
                    title: "Haltestelle Domplatz wird zum „Platz für alle“",
                    link: "https://www.mvbnet.de/haltestelle-domplatz-wird-zum-platz-fuer-alle/",
                    date: "31. Juli 2026",
                    image: "https://www.mvbnet.de//files/2026/07/310726_MVB_CSD1-846x400.jpg",
                    teaser: "Anlässlich des Christopher Street Days in Magdeburg gestaltet die MVB die Straßenbahnhaltestelle Domplatz für einen Monat in Regenbogenfarben.",
                    category: "Events & Freizeit"
                },
                {
                    id: "fb_5",
                    title: "MVB startet neue Mobilitäts-App als Testversion",
                    link: "https://www.mvbnet.de/mvb-startet-neue-mobilitaets-app-als-testversion/",
                    date: "28. Juli 2026",
                    image: "https://www.mvbnet.de//files/2026/07/mockup2-mvb-app-846x400.jpg",
                    teaser: "Die Magdeburger Verkehrsbetriebe bündeln Fahrplanauskunft, Ticketkauf und Serviceangebote in einer neuen modernen Mobilitäts-App.",
                    category: "Digital & Service"
                },
                {
                    id: "fb_6",
                    title: "Gewinnaktion: Pyro Games 2026",
                    link: "https://www.mvbnet.de/gewinnaktion-pyro-games-2026/",
                    date: "24. Juli 2026",
                    image: "https://www.mvbnet.de//files/2026/07/Medium-Rectangel-Pyro-MD26-MVB-300x250px2.jpg",
                    teaser: "Wenn der Himmel über dem Elbauenpark in leuchtenden Farben erstrahlt und Feuerwerk zu einer Show verschmilzt: Jetzt Freikarten gewinnen!",
                    category: "Aktion & Tickets"
                }
            ];
            renderNewsFeed(rawNewsData);
        } finally {
            if (newsLoading) newsLoading.hidden = true;
            if (newsList) newsList.style.display = 'grid';
        }
    }

    function renderNewsFeed(items) {
        if (!newsList) return;
        newsList.innerHTML = '';

        if (!items || items.length === 0) {
            if (newsEmpty) newsEmpty.hidden = false;
            return;
        }

        if (newsEmpty) newsEmpty.hidden = true;

        items.forEach(item => {
            const card = document.createElement('article');
            card.className = 'news-card glass-card';
            card.style.cursor = 'pointer';

            const hasImg = !!item.image;
            const imgMarkup = hasImg
                ? `<div class="news-card-media">
                     <img src="${escapeHtml(item.image)}" alt="${escapeHtml(item.title)}" class="news-card-img" loading="lazy" onerror="this.parentElement.classList.add('no-image'); this.style.display='none';">
                   </div>`
                : `<div class="news-card-media no-image"></div>`;

            card.innerHTML = `
                ${imgMarkup}
                <div class="news-card-body">
                  <div class="news-card-meta">
                    <span class="news-card-date">📅 ${escapeHtml(item.date)}</span>
                    <span class="news-card-source">mvbnet.de</span>
                  </div>
                  <h3 class="news-card-title">
                    <span class="news-title-link">${formatTransitText(item.title)}</span>
                  </h3>
                  <p class="news-card-teaser">${formatTransitText(item.teaser)}</p>
                  <div class="news-card-footer">
                    <button class="news-read-more-btn" aria-label="Artikel ${escapeHtml(item.title)} in der App lesen">
                      <span>📖 In der App lesen</span> <span class="arrow-icon" aria-hidden="true">→</span>
                    </button>
                  </div>
                </div>
            `;

            card.addEventListener('click', (e) => {
                e.preventDefault();
                openNewsArticle(item);
            });

            newsList.appendChild(card);
        });
    }

    if (refreshNewsBtn) {
        refreshNewsBtn.addEventListener('click', () => {
            fetchNews(true);
            showToast('Meldungen aktualisiert 📰', 'info');
        });
    }

    // Automatic Live Background Polling for New MVB News (every 3 minutes)
    setInterval(() => {
        if (newsFetchedOnce) {
            fetch(`${API_BASE}/news?_=${Date.now()}`)
                .then(r => r.ok ? r.json() : null)
                .then(latestNews => {
                    if (Array.isArray(latestNews) && latestNews.length > 0) {
                        const topNew = latestNews[0];
                        const topOld = rawNewsData[0];
                        if (topOld && topNew.id !== topOld.id) {
                            rawNewsData = latestNews;
                            renderNewsFeed(rawNewsData);
                            showToast('Neue MVB-Meldung eingetroffen 📰', 'info');
                        }
                    }
                })
                .catch(() => {});
        }
    }, 180000);

    // Also re-check when the user returns to the tab
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && newsFetchedOnce) {
            fetch(`${API_BASE}/news?_=${Date.now()}`)
                .then(r => r.ok ? r.json() : null)
                .then(latestNews => {
                    if (Array.isArray(latestNews) && latestNews.length > 0) {
                        const topNew = latestNews[0];
                        const topOld = rawNewsData[0];
                        if (topOld && topNew.id !== topOld.id) {
                            rawNewsData = latestNews;
                            renderNewsFeed(rawNewsData);
                        }
                    }
                })
                .catch(() => {});
        }
    });

    // Start PWA / Render cold start loading screen status message rotation
    const loadingStatusText = document.getElementById('loadingStatusText');
    if (loadingStatusText) {
        let elapsed = 0;
        loadingStatusInterval = setInterval(() => {
            elapsed += 2;
            if (elapsed === 6) {
                loadingStatusText.textContent = 'Server-Instanz wacht auf... (Das kann bis zu 50 Sek. dauern)';
            } else if (elapsed === 16) {
                loadingStatusText.textContent = 'Schnittstellen werden initialisiert...';
            } else if (elapsed === 26) {
                loadingStatusText.textContent = 'Fahrplan-Daten werden geladen...';
            } else if (elapsed === 36) {
                loadingStatusText.textContent = 'Bereitstellen des Live-Portals...';
            }
        }, 2000);
    }

    // Live-Netzkarte
    window.MVBApp = {
        apiBase: API_BASE,
        escapeHtml, getLuminance, showToast, formatPlatform, announceToScreenReader,
        handleItemSelection, openTripView, switchTab, setPlanView, scrollToResults, setupAutocomplete,
        resolveStationFromText, fetchDepartures, applyTheme: (t) => applyTheme(t),
        getCurrentStation: () => currentStation,
        getTheme: () => currentTheme,
        setCurrentStation: (st) => {
            currentStation = st;
            stationInput.value = st ? st.name : '';
            if (clearStationBtn) clearStationBtn.hidden = !stationInput.value;
        },
        isNowMode: () => isNowModeActive,
        getPlanView: () => currentPlanView,
        getDateTime: () => ({ date: depDate.value, time: depTime.value }),
        setDuration: (v) => { if (depDuration) depDuration.value = String(v); },
        submit: () => submitDepBtn.click(),
    };
    document.dispatchEvent(new CustomEvent('mvb:app-ready'));

    if (window.LiveMap) {
        window.LiveMap.init({
            apiBase: API_BASE,
            onOpenJourney: (dep) => {
                activeJourneyData = dep;
                openJourneyMobileModal(dep);
            }
        });
        window.LiveMap.setTheme(currentTheme === 'wings' ? 'wings' : (['fif', 'fcm'].includes(currentTheme) ? 'dark' : currentTheme));
    }

    // Initial view: Home, or the tab requested via ?tab= (push notifications, app shortcuts)
    const VALID_TABS = ['home', 'departures', 'connections', 'map', 'alerts', 'tickets', 'news'];
    const requestedTab = new URLSearchParams(window.location.search).get('tab');
    setPlanView(requestedTab === 'connections' ? 'routes' : (requestedTab === 'departures' ? 'board' : currentPlanView));
    switchTab(VALID_TABS.includes(requestedTab) ? requestedTab : 'home');
    if (requestedTab && window.history.replaceState) {
        window.history.replaceState(null, '', window.location.pathname);
    }

    // A tapped notification while the app is already open
    if ('serviceWorker' in navigator) {
        navigator.serviceWorker.addEventListener('message', (e) => {
            const tab = e.data && e.data.type === 'open-tab' ? e.data.tab : null;
            if (tab && VALID_TABS.includes(tab)) {
                switchTab(tab);
                window.scrollTo({ top: 0, behavior: 'smooth' });
                if (tab === 'alerts' && typeof fetchDisruptions === 'function') fetchDisruptions(true);
            }
        });
    }

    // Boot gate: only leave the loading screen once the server answers – otherwise fail right there
    function showBootError(offline) {
        const scr = document.getElementById('app-loading-screen');
        if (!scr) return;
        if (loadingStatusInterval) { clearInterval(loadingStatusInterval); loadingStatusInterval = null; }
        scr.classList.add('boot-error');
        const box = scr.querySelector('.loading-container');
        let panel = scr.querySelector('.boot-error-panel');
        if (!panel) {
            panel = document.createElement('div');
            panel.className = 'boot-error-panel';
            panel.setAttribute('role', 'alert');
            (box || scr).appendChild(panel);
        }
        panel.innerHTML = `
            <div class="boot-error-icon" aria-hidden="true">${offline ? '📡' : '🔌'}</div>
            <h2>${offline ? 'Du bist offline' : 'Keine Verbindung zum Server'}</h2>
            <p>${offline ? 'Sobald du wieder Netz hast, geht\'s weiter.' : 'Der Server antwortet gerade nicht. Prüf dein Internet oder versuch es gleich nochmal.'}</p>
            <div class="boot-error-actions">
                <button type="button" class="boot-retry">Nochmal versuchen</button>
                <button type="button" class="boot-skip">Trotzdem öffnen</button>
            </div>`;
        panel.querySelector('.boot-retry').addEventListener('click', () => location.reload());
        panel.querySelector('.boot-skip').addEventListener('click', () => {
            scr.classList.add('fade-out');
            setTimeout(() => scr.remove(), 500);
        });
        if (offline) window.addEventListener('online', () => location.reload(), { once: true });
    }

    async function bootCheck() {
        const saved = () => window.MVBOffline && currentStation && window.MVBOffline.load('dep', currentStation.id);
        if (navigator.onLine === false) { if (saved()) { hideLoadingScreen(); return; } showBootError(true); return; }
        const tries = [20000, 20000, 25000];
        for (let i = 0; i < tries.length; i++) {
            const ctrl = 'AbortController' in window ? new AbortController() : null;
            const timer = ctrl ? setTimeout(() => ctrl.abort(), tries[i]) : null;
            try {
                const res = await fetch(`${API_BASE}/status?_=${Date.now()}`, { signal: ctrl ? ctrl.signal : undefined });
                if (timer) clearTimeout(timer);
                if (res.ok || res.status === 404) { hideLoadingScreen(); return; }
            } catch (e) {
                if (timer) clearTimeout(timer);
                if (navigator.onLine === false) { if (saved()) { hideLoadingScreen(); return; } showBootError(true); return; }
            }
            if (i < tries.length - 1) await new Promise(r => setTimeout(r, 1000 * (i + 1)));
        }
        if (saved()) { hideLoadingScreen(); return; }
        showBootError(false);
    }
    // back online: refresh the stale list right away
    window.addEventListener('online', () => {
        if (departuresStaleAt && currentPlanView !== 'routes') fetchDepartures(true);
    });
    window.addEventListener('offline', () => {
        if (departuresCache.length && !departuresStaleAt && window.MVBOffline) {
            departuresStaleAt = Date.now();
            window.MVBOffline.banner(departuresList, departuresStaleAt, 'Zuletzt geladene Abfahrten');
            updateBoardHeader();
        }
    });
    window.__mvbBootGate = true;
    bootCheck();
});
