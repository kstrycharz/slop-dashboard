/* ============================================================
   API CLIENT — pure WebSocket push
   Server sends full data payloads on connect + whenever workers update.
   No HTTP polling. Falls back to mock if WS unreachable; recovers to
   live automatically (and silently) when the socket comes back.
   ============================================================ */
(function () {
  const HTTP = (window.DASH_CONFIG && window.DASH_CONFIG.httpBase) || window.location.origin;
  const WS   = (window.DASH_CONFIG && window.DASH_CONFIG.wsBase)   || `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}/ws`;

  const PING_INTERVAL = 25000;   // client heartbeat
  const STALE_TIMEOUT = 70000;   // no traffic for this long => assume dead socket

  const state = {};
  const listeners = {};
  let mode = 'connecting';

  function emit(channel, data) {
    (listeners[channel] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } });
  }
  function setState(key, data) { state[key] = data; }

  const API = {
    on(channel, fn)  { (listeners[channel] = listeners[channel] || []).push(fn); return API; },
    get(key)         { return state[key]; },
    mode()           { return mode; },
    onMode(fn)       { API._modeFn = fn; if (fn) fn(mode); },
    // Inject data directly (e.g. from an HTTP fetch response) — same as a WS message
    inject(channel, data) { setState(channel, data); emit(channel, data); },
    http:            HTTP,
  };
  function setMode(m) { if (m === mode) return; mode = m; if (API._modeFn) API._modeFn(m); }

  // ---------------- LIVE MODE — pure WebSocket ----------------
  let _ws = null;
  let _reconnectDelay = 2000;
  let _reconnectTimer = null;
  let _liveConfirmed = false;
  let _lastTraffic = 0;
  let _pingTimer = null;

  function connectWS() {
    if (_ws && (_ws.readyState === WebSocket.OPEN || _ws.readyState === WebSocket.CONNECTING)) return;
    if (!_liveConfirmed && !_mockActive) setMode('connecting'); // don't stomp the Demo badge during background retries
    try { _ws = new WebSocket(WS); } catch (e) { scheduleReconnect(); fallbackMock(); return; }
    const ws = _ws;

    ws.onopen = () => {
      _reconnectDelay = 2000;
      _lastTraffic = Date.now();
    };

    ws.onmessage = (ev) => {
      _lastTraffic = Date.now();
      try {
        const msg = JSON.parse(ev.data);
        if (!msg.channel || msg.data === undefined) return;

        if (!_liveConfirmed) {
          _liveConfirmed = true;
          stopMock();           // live data wins — kill the simulator
          setMode('live');
        } else {
          setMode('live');      // recovered after a drop
        }

        if (msg.channel.indexOf('sys:') === 0) return; // heartbeat replies etc.

        setState(msg.channel, msg.data);
        emit(msg.channel, msg.data);
      } catch (e) {}
    };

    ws.onclose = () => {
      if (ws !== _ws) return;
      scheduleReconnect();
    };

    ws.onerror = () => { try { ws.close(); } catch (e) {} };

    // If no data ever arrives, show demo data while we keep retrying
    setTimeout(() => { if (!_liveConfirmed) fallbackMock(); }, 5000);
  }

  function scheduleReconnect() {
    if (_reconnectTimer) return;
    _reconnectTimer = setTimeout(() => {
      _reconnectTimer = null;
      _reconnectDelay = Math.min(_reconnectDelay * 1.5, 30000);
      connectWS();
    }, _reconnectDelay);
  }

  function reconnectNow() {
    if (_ws && _ws.readyState === WebSocket.OPEN) return;
    if (_reconnectTimer) { clearTimeout(_reconnectTimer); _reconnectTimer = null; }
    _reconnectDelay = 2000;
    connectWS();
  }

  // Heartbeat: keeps proxies from idling the socket out and detects
  // half-dead connections (e.g. after laptop sleep / phone lock).
  function startHeartbeat() {
    if (_pingTimer) return;
    _pingTimer = setInterval(() => {
      if (!_ws || _ws.readyState !== WebSocket.OPEN) return;
      if (Date.now() - _lastTraffic > STALE_TIMEOUT) {
        try { _ws.close(); } catch (e) {}   // onclose -> reconnect
        return;
      }
      try { _ws.send('ping'); } catch (e) {}
    }, PING_INTERVAL);
  }

  // Reconnect immediately when the tab wakes up or the network returns
  document.addEventListener('visibilitychange', () => { if (!document.hidden) reconnectNow(); });
  window.addEventListener('online', reconnectNow);
  window.addEventListener('pageshow', reconnectNow);

  // ---------------- MOCK MODE ----------------
  let _mockActive = false;
  let _mockTimers = [];

  function fallbackMock() {
    if (_liveConfirmed || _mockActive) return;
    _mockActive = true;
    setMode('mock');
    seedMock();
    _mockTimers = [
      setInterval(simulateTick, 3200),
      setInterval(simulateSlow, 30000),
    ];
  }

  function stopMock() {
    if (!_mockActive) return;
    _mockActive = false;
    _mockTimers.forEach(clearInterval);
    _mockTimers = [];
  }

  function seedMock() {
    setState('portfolio:summary',  MOCK.summary());
    setState('portfolio:holdings', MOCK.holdings());
    setState('portfolio:movers',   MOCK.movers(10));
    setState('portfolio:history',  MOCK.history('week'));
    setState('espp:holdings',      MOCK.espp());
    setState('news:global',        MOCK.global());
    setState('news:cyber',         MOCK.cyber());
    setState('truth:posts',        MOCK.truth());
    setState('weather:current',    MOCK.weather());
    setState('ai:briefing',        { briefing: MOCK.briefing() });
    setState('ai:portfolio',       MOCK.portfolioAnalysis());
    setState('ai:cyber',           MOCK.cyberDigest());
    Object.keys(state).forEach(k => emit(k, state[k]));
    emit('refresh', { mode: 'mock' });
  }

  function simulateTick() {
    if (!_mockActive) return;
    const holdings = state['portfolio:holdings'];
    if (!holdings) return;
    let dayDollarTotal = 0, equityTotal = 0, costTotal = 0;
    holdings.forEach(h => {
      const wiggle = (Math.random() - 0.48) * (h.current_price * 0.0016);
      h.current_price = +(h.current_price + wiggle).toFixed(2);
      h.equity = +(h.current_price * h.quantity).toFixed(2);
      const prevClose = h.current_price / (1 + h.percent_change_today / 100);
      h.percent_change_today = +(((h.current_price - prevClose) / prevClose) * 100 + (Math.random() - 0.48) * 0.05).toFixed(2);
      h.dollar_change_today = +((h.current_price - prevClose) * h.quantity).toFixed(2);
      const cost = h.average_buy_price * h.quantity;
      h.total_return_dollar = +(h.equity - cost).toFixed(2);
      h.total_return_percent = +((h.total_return_dollar / cost) * 100).toFixed(2);
      h.updated_at = new Date().toISOString();
      dayDollarTotal += h.dollar_change_today; equityTotal += h.equity; costTotal += cost;
    });
    holdings.sort((a, b) => b.equity - a.equity);

    const summary = state['portfolio:summary'];
    if (summary) {
      summary.total_equity = +equityTotal.toFixed(2);
      summary.total_return_dollar = +(equityTotal - costTotal).toFixed(2);
      summary.total_return_percent = +(((equityTotal - costTotal) / costTotal) * 100).toFixed(2);
      summary.daily_change_dollar = +dayDollarTotal.toFixed(2);
      summary.daily_change_percent = +((dayDollarTotal / (equityTotal - dayDollarTotal)) * 100).toFixed(2);
      summary.updated_at = new Date().toISOString();
    }
    const movers = holdings.map(h => ({ ticker: h.ticker, name: h.name, percent_change: h.percent_change_today, dollar_change: h.dollar_change_today, direction: h.percent_change_today >= 0 ? 'up' : 'down' }))
      .sort((a, b) => Math.abs(b.percent_change) - Math.abs(a.percent_change));
    setState('portfolio:movers', movers);

    const hist = state['portfolio:history'];
    if (hist && hist.equity_historicals) {
      hist.equity_historicals.push({ adjusted_close_equity: summary.total_equity, begins_at: new Date().toISOString() });
      if (hist.equity_historicals.length > 60) hist.equity_historicals.shift();
    }

    const espp = state['espp:holdings'];
    if (espp) {
      espp.current_price = +(espp.current_price + (Math.random() - 0.48) * 0.25).toFixed(2);
      espp.current_value = +(espp.current_price * espp.shares).toFixed(2);
      const cost = espp.cost_basis * espp.shares;
      espp.total_return_dollar = +(espp.current_value - cost).toFixed(2);
      espp.total_return_percent = +((espp.total_return_dollar / cost) * 100).toFixed(2);
    }

    emit('portfolio:holdings', holdings);
    emit('portfolio:summary', summary);
    emit('portfolio:movers', movers);
    emit('portfolio:history', hist);
    emit('espp:holdings', espp);
  }

  function simulateSlow() {
    if (!_mockActive) return;
    const wx = state['weather:current'];
    if (wx) {
      wx.current.temperature_f = +(wx.current.temperature_f + (Math.random() - 0.5) * 0.6).toFixed(0);
      wx.current.wind_mph = Math.max(2, +(wx.current.wind_mph + (Math.random() - 0.5)).toFixed(0));
      emit('weather:current', wx);
    }
  }

  // ---------------- BOOT ----------------
  function boot() {
    connectWS();
    startHeartbeat();
  }

  API.boot = boot;
  window.API = API;
})();
