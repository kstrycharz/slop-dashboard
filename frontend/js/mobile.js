/* ============================================================
   MOBILE — boot, clock, channel wiring, swiper, panel overrides
   ============================================================ */
(function () {
  /* ---------- Stub AutoScroll so panels.js doesn't throw ---------- */
  window.AutoScroll = { refresh: function(){}, refreshTicker: function(){}, initVertical: function(){}, initTicker: function(){} };

  /* ---------- Shorthand ---------- */
  const $ = (id) => document.getElementById(id);

  /* ---------- Clock (ET) ---------- */
  function tickClock() {
    const now = new Date();
    const et = now.toLocaleString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit', hour12: true });
    $('clock-m').textContent = et + ' ET';
    updateMarket(now);
  }

  function updateMarket(now) {
    // formatToParts — avoids the new Date(localeString) re-parse bug where
    // the browser applies its own local timezone to the resulting string.
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/New_York', weekday: 'short', hour: 'numeric', minute: '2-digit', hour12: false,
    }).formatToParts(now);
    const get = function (t) { const p = parts.find(function (x) { return x.type === t; }); return p ? p.value : ''; };
    const DAY_MAP = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
    const day = DAY_MAP[get('weekday')];
    const mins = parseInt(get('hour'), 10) * 60 + parseInt(get('minute'), 10);
    const open = day >= 1 && day <= 5 && mins >= 570 && mins < 960;
    const badge = $('mkt-badge');
    if (open) {
      badge.className = 'mkt-badge mkt-open';
      badge.innerHTML = '<span class="dot"></span> Open';
    } else {
      badge.className = 'mkt-badge mkt-closed';
      badge.innerHTML = '<span class="dot"></span> Closed';
    }
  }
  setInterval(tickClock, 1000);
  tickClock();

  /* ---------- Connection indicator ---------- */
  API.onMode(function (m) {
    const el = $('conn');
    if (m === 'live')            { el.className = 'conn live'; el.innerHTML = '<span class="led"></span> Live'; }
    else if (m === 'mock')       { el.className = 'conn mock'; el.innerHTML = '<span class="led"></span> Demo'; }
    else if (m === 'connecting') { el.className = 'conn';      el.innerHTML = '<span class="led"></span>…'; }
    else                         { el.className = 'conn down'; el.innerHTML = '<span class="led"></span> Off'; }
  });

  /* ==========================================================
     AI SWIPER — 4 slides: Briefing / Global / Cyber / Portfolio
     ========================================================== */
  const SWIPE_SLIDES = ['briefing', 'global', 'cyber', 'portfolio'];
  const SWIPE_CFG = {
    briefing:  { card: 'sw--briefing',  bodyId: 'briefing-text',  metaId: 'briefing-meta',  labelId: null },
    global:    { card: 'sw--global',    bodyId: 'swipe-body-1',   metaId: 'swipe-meta-1',   labelId: 'swipe-label-1' },
    cyber:     { card: 'sw--cyber',     bodyId: 'swipe-body-2',   metaId: 'swipe-meta-2',   labelId: 'swipe-label-2' },
    portfolio: { card: 'sw--portfolio', bodyId: 'swipe-body-3',   metaId: 'swipe-meta-3',   labelId: 'swipe-label-3' },
  };
  let _swipeIdx = 0;
  let _autoTimer = null;
  let _pauseUntil = 0;

  function _goToSlide(idx) {
    if (idx < 0) idx = SWIPE_SLIDES.length - 1;
    if (idx >= SWIPE_SLIDES.length) idx = 0;
    _swipeIdx = idx;

    const track = $('ai-swiper-track');
    if (track) track.style.transform = 'translateX(-' + (idx * 25) + '%)';

    const card = $('ai-swiper-card');
    if (card) {
      card.className = 'mc';
      card.classList.add(SWIPE_CFG[SWIPE_SLIDES[idx]].card);
    }

    // Update dots
    document.querySelectorAll('#ai-swiper-footer .sdot').forEach(function(dot, i) {
      dot.classList.toggle('active', i === idx);
    });
  }

  function _autoAdvance() {
    if (Date.now() < _pauseUntil) return;
    _goToSlide(_swipeIdx + 1);
  }

  _autoTimer = setInterval(_autoAdvance, 8000);

  // Touch swipe handling
  (function attachSwipe() {
    const card = $('ai-swiper-card');
    if (!card) return;
    let tx0 = 0, ty0 = 0;
    card.addEventListener('touchstart', function(e) {
      tx0 = e.touches[0].clientX;
      ty0 = e.touches[0].clientY;
    }, { passive: true });
    card.addEventListener('touchend', function(e) {
      const dx = e.changedTouches[0].clientX - tx0;
      const dy = e.changedTouches[0].clientY - ty0;
      if (Math.abs(dx) > Math.abs(dy) && Math.abs(dx) > 40) {
        _pauseUntil = Date.now() + 15000; // pause auto-advance 15s after manual swipe
        _goToSlide(_swipeIdx + (dx < 0 ? 1 : -1));
      }
    }, { passive: true });
  })();

  // Override window.Carousel so panels.js routes global/cyber/portfolio to swipe slides
  window.Carousel = {
    update: function(key, label, html, meta) {
      const cfg = SWIPE_CFG[key];
      if (!cfg) return;
      const bodyEl = $(cfg.bodyId);
      if (bodyEl) bodyEl.innerHTML = html || '—';
      const metaEl = $(cfg.metaId);
      if (metaEl) metaEl.textContent = meta || '—';
      if (cfg.labelId) {
        const lblEl = $(cfg.labelId);
        if (lblEl) lblEl.textContent = label;
      }
      // If this is the currently-visible slide, no transition needed — already visible
    },
  };

  // Progress bar for briefing slide
  function prog(id, on) {
    const el = $(id);
    if (el) el.classList.toggle('active', on);
  }
  prog('global-progress', true);

  // Init card to briefing style
  _goToSlide(0);

  /* ---------- Mobile panel renderers ---------- */

  function renderPortfolio() {
    const s = API.get('portfolio:summary');
    if (!s) return;

    const eq = $('pf-equity-val-m');
    if (eq) {
      const p = F.equityParts(s.total_equity);
      eq.innerHTML = p.dollars + '<span class="cents">' + p.cents + '</span>';
    }

    const day = $('pf-day-chip-m');
    if (day) {
      day.className = 'chip ' + F.updir(s.daily_change_dollar);
      day.innerHTML = '<span class="chip-label">Today</span>' + F.usdSigned(s.daily_change_dollar) + ' ' + F.pct(s.daily_change_percent);
    }
    const tot = $('pf-tot-chip-m');
    if (tot) {
      tot.className = 'chip ' + F.updir(s.total_return_dollar);
      tot.innerHTML = '<span class="chip-label">Lifetime</span>' + F.usdSigned(s.total_return_dollar) + ' ' + F.pct(s.total_return_percent);
    }

    const sync = $('pf-updated-m');
    if (sync) {
      const et = F.etTime(s.updated_at);
      sync.textContent = et ? 'SYNC ' + F.ago(s.updated_at) + ' · ' + et : 'SYNC —';
    }
  }

  function renderSpark() {
    const h = API.get('portfolio:history');
    if (!h || !h.equity_historicals) return;
    const pts = h.equity_historicals.map(function(p){ return +p.adjusted_close_equity; }).filter(function(v){ return !isNaN(v); });
    if (pts.length < 2) return;
    const W = 400, H = 60, pad = 2;
    const min = Math.min.apply(null, pts), max = Math.max.apply(null, pts);
    const rng = (max - min) || 1;
    const xs = function(i){ return (i / (pts.length - 1)) * W; };
    const ys = function(v){ return H - pad - ((v - min) / rng) * (H - pad * 2); };
    let d = '';
    pts.forEach(function(v, i){ d += (i ? 'L' : 'M') + xs(i).toFixed(1) + ' ' + ys(v).toFixed(1) + ' '; });
    const area = d + 'L' + W + ' ' + H + ' L0 ' + H + ' Z';
    const up = pts[pts.length - 1] >= pts[0];
    const col = up ? 'var(--gain)' : 'var(--loss)';
    const svg = $('pf-spark-svg-m');
    if (!svg) return;
    svg.innerHTML =
      '<defs><linearGradient id="sparkg-m" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + col + '" stop-opacity="0.28"/>' +
      '<stop offset="100%" stop-color="' + col + '" stop-opacity="0"/></linearGradient></defs>' +
      '<path d="' + area + '" fill="url(#sparkg-m)"/>' +
      '<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="2" stroke-linejoin="round"/>' +
      '<circle cx="' + xs(pts.length-1).toFixed(1) + '" cy="' + ys(pts[pts.length-1]).toFixed(1) + '" r="3" fill="' + col + '"/>';
    const lo = $('pf-spark-lo-m'), hi = $('pf-spark-hi-m');
    if (lo) lo.textContent = F.compact(pts[0]);
    if (hi) hi.textContent = F.compact(pts[pts.length - 1]);
  }

  function renderMover() {
    const m = API.get('portfolio:movers');
    if (!m || !m.length) return;
    const top = m[0];
    const dir = top.percent_change >= 0 ? 'up' : 'down';
    const el = $('mover-hero-m');
    if (!el) return;
    el.className = 'mover-hero ' + dir;
    el.innerHTML =
      '<div class="arrow">' + (dir === 'up' ? '▲' : '▼') + '</div>' +
      '<div><div class="mtick">' + F.esc(top.ticker) + '</div>' +
      '<div class="mname">' + F.esc(top.name) + '</div></div>' +
      '<div class="mpct"><div class="badge">Top Mover · Today</div>' +
      '<div class="p">' + F.pct(top.percent_change) + '</div>' +
      '<div class="d">' + F.usdSigned(top.dollar_change) + '</div></div>';
  }

  function renderTicker() {
    const hs = API.get('portfolio:holdings');
    const el = $('m-ticker');
    if (!hs || !el) return;
    el.innerHTML = hs.map(function(h) {
      const dir = h.percent_change_today >= 0 ? 'up' : 'down';
      return '<div class="tk-m">' +
        '<span class="sym">' + F.esc(h.ticker) + '</span>' +
        '<span class="px">' + F.usd(h.current_price) + '</span>' +
        '<span class="chg ' + dir + '">' + (dir === 'up' ? '▲' : '▼') + ' ' + F.pct(h.percent_change_today) + '</span>' +
        '</div>';
    }).join('');
  }

  function renderGlobal() {
    const arts = API.get('news:global');
    const el = $('m-global-list');
    if (!arts || !el) return;
    el.innerHTML = arts.slice(0, 20).map(function(a) {
      const hasTickers = a.tickers && a.tickers.length;
      const tk = (a.tickers || []).map(function(t) {
        const s = a.sentiment === 'positive' ? 'up' : a.sentiment === 'negative' ? 'down' : '';
        return '<span class="tickerchip ' + s + '">' + F.esc(t) + '</span>';
      }).join('');
      return '<div class="nart-m' + (hasTickers ? ' fin' : '') + '">' +
        '<div class="top"><span class="src">' + F.esc(a.source) + '</span>' +
        (tk ? tk : '') +
        '<span class="time">' + F.ago(a.published_at) + '</span></div>' +
        '<div class="ttl">' + F.esc(a.title) + '</div>' +
        (a.summary ? '<div class="sum">' + F.esc(a.summary.slice(0, 160)) + '</div>' : '') +
        '</div>';
    }).join('');
  }

  function renderCyber() {
    const arts = API.get('news:cyber');
    const el = $('m-cyber-list');
    if (!arts || !el) return;
    const VALID_TAGS = new Set(['cmmc','ai','dib','threat','policy','breach']);
    el.innerHTML = arts.slice(0, 15).map(function(a) {
      const tags = (a.tags || []).filter(function(t){ return VALID_TAGS.has(t); });
      const tagHTML = tags.map(function(t){ return '<span class="ctag ' + t + '">' + F.esc(t.toUpperCase()) + '</span>'; }).join('');
      return '<div class="cyber-art-m">' +
        '<div class="c-ttl">' + F.esc(a.title) + '</div>' +
        '<div class="c-meta"><span class="c-src">' + F.esc(a.source || '') + '</span>' +
        '<span class="c-src" style="color:var(--tx-4)">· ' + F.ago(a.published_at) + '</span>' +
        tagHTML + '</div></div>';
    }).join('');
  }

  function renderWeather() {
    const w = API.get('weather:current');
    if (!w || !w.current) return;
    const c = w.current;
    const locEl = $('wx-loc-m');
    if (locEl) locEl.innerHTML = '<span style="color:var(--acc)">◉</span> ' + F.esc(c.location || 'Orchard Park, NY');
    const tmp = $('wx-temp-m');
    if (tmp) tmp.innerHTML = Math.round(c.temperature_f) + '<span class="deg">°</span>';
    const ico = $('wx-ico-m'); if (ico) ico.textContent = F.wxIcon(c.condition);
    const cond = $('wx-cond-t-m'); if (cond) cond.textContent = c.condition;
    const feels = $('wx-feels-m'); if (feels) feels.textContent = 'Feels ' + Math.round(c.feels_like_f) + '°';
    const stats = $('wx-stats-m');
    if (stats) stats.innerHTML =
      stat('Humidity', c.humidity + '%') +
      stat('Wind', Math.round(c.wind_mph) + ' mph ' + c.wind_direction) +
      stat('Visibility', c.visibility_miles + ' mi') +
      stat('Updated', F.ago(c.updated_at) + ' ago');
    const fc = $('wx-forecast-m');
    if (fc) fc.innerHTML = (w.forecast || []).map(function(f) {
      return '<div class="wx-fc-row-m">' +
        '<span class="wx-fc-day-m">' + F.esc(f.date) + '</span>' +
        '<span class="wx-fc-ico-m">' + F.wxIcon(f.condition) + '</span>' +
        '<span class="wx-fc-cond-m">' + F.esc(f.condition) + '</span>' +
        '<span class="wx-fc-pop-m">' + (f.precipitation_chance > 5 ? '💧' + f.precipitation_chance + '%' : '') + '</span>' +
        '<span class="wx-fc-temp-m"><span class="hi">' + Math.round(f.high_f) + '°</span> <span class="lo">' + Math.round(f.low_f) + '°</span></span>' +
        '</div>';
    }).join('');
    function stat(k, v) { return '<div class="wx-stat-m"><div class="k">' + k + '</div><div class="v">' + v + '</div></div>'; }
  }

  function renderESPP() {
    const e = API.get('espp:holdings');
    const el = $('m-espp-body');
    if (!e || !el) return;
    const dir = F.updir(e.total_return_dollar), sgn = F.sign(e.total_return_dollar);
    el.innerHTML =
      '<div class="espp-top-m"><div class="espp-sym-m"><span class="t">' + F.esc(e.ticker) + '</span>' +
      '<span class="n">' + F.esc(e.name) + '</span></div>' +
      '<span class="espp-badge-m">ESPP</span></div>' +
      '<div class="espp-val-m"><span class="v">' + F.usd(e.current_value, 2) + '</span>' +
      '<span class="chip ' + dir + '">' + F.pct(e.total_return_percent) + '</span></div>' +
      '<div class="espp-grid-m">' +
      cell('Shares', e.shares.toFixed(2)) + cell('Cost Basis', F.usd(e.cost_basis)) + cell('Price', F.usd(e.current_price)) +
      '</div>' +
      '<div class="espp-pnl-m"><span style="color:var(--tx-4)">Unrealized P&amp;L</span>' +
      '<span class="' + sgn + '" style="font-weight:600">' + F.usdSigned(e.total_return_dollar) + '</span></div>';
    function cell(k, v) { return '<div class="espp-cell-m"><div class="k">' + k + '</div><div class="v">' + v + '</div></div>'; }
  }

  /* ---------- Wire channels ---------- */
  const map = {
    'ai:briefing':        function() { Panels.briefing(); },
    'portfolio:summary':  function() { renderPortfolio(); },
    'portfolio:history':  function() { renderSpark(); },
    'portfolio:movers':   function() { renderMover(); },
    'portfolio:holdings': function() { renderTicker(); },
    'espp:holdings':      function() { renderESPP(); },
    'news:global':        function() { renderGlobal(); },
    'ai:global':          function() { prog('global-progress', false); Panels.aiSummaryGlobal(); },
    'news:cyber':         function() { renderCyber(); },
    'ai:cyber':           function() { Panels.aiSummaryCyber(); },
    'weather:current':    function() { renderWeather(); Panels.aiSummaryWeather(); },
    'ai:portfolio':       function() { Panels.aiPortfolio(); },
  };
  Object.entries(map).forEach(function(entry) {
    API.on(entry[0], function() { try { entry[1](); } catch(e) { console.error(entry[0], e); } });
  });

  /* ---------- Trigger portfolio analysis on first holdings load ---------- */
  var _triggered = false;
  API.on('portfolio:holdings', function() {
    if (_triggered) return;
    _triggered = true;
    fetch(API.http + '/ai/analyze-portfolio')
      .then(function(r) { return r.json(); })
      .then(function(data) { API.inject('ai:portfolio', data); })
      .catch(function() {});
  });

  /* ---------- Briefing stream ---------- */
  Panels.briefingStream();

  /* ---------- Boot ---------- */
  API.boot();
})();
