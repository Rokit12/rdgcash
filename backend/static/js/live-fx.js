/* RDGCASH live FX: polls /api/v1/rates/ and re-prices the page in place.
 *
 *  [data-fx-status]                 → "Live · updated 8s ago"
 *  [data-fx-pair="USD:KES"]         → mid rate for 1 USD in KES (flashes on change)
 *  [data-fx-change="KES"]           → 24h change vs USD
 *  #fx-total[data-home="USD"] + .wallet-chip[data-cur][data-bal] → live total balance
 *  window "fx:update" event         → other scripts (live quote) re-run
 */
(function () {
  const URL_ = document.currentScript.dataset.url;
  let last = null, poll = 10, timer;
  const fmt = (n, d) => Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const pairRate = (r, a, b) => Number(r[b]) / Number(r[a]);
  const digits = v => (v >= 100 ? 2 : v >= 1 ? 4 : 6);

  function ago(s) { return s == null ? "never" : s < 60 ? s + "s ago" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago"; }

  function renderStatus(d) {
    document.querySelectorAll("[data-fx-status]").forEach(el => {
      const label = d.paused ? "Rates paused" : d.stale ? "Rates delayed" : "Live";
      el.innerHTML = `<span class="live-dot ${d.stale || d.paused ? "stale" : ""}"></span>${label} · updated ${ago(d.age_seconds)}` +
        (d.simulated ? ' <span class="sim-badge">Simulated feed</span>' : "");
    });
  }

  function apply(d) {
    const r = d.rates;
    renderStatus(d);
    document.querySelectorAll("[data-fx-pair]").forEach(el => {
      const [a, b] = el.dataset.fxPair.split(":"), v = pairRate(r, a, b), prev = Number(el.dataset.v || 0);
      el.textContent = fmt(v, digits(v));
      if (prev && v !== prev) {
        const card = el.closest(".tick") || el;
        card.classList.remove("up", "down"); void card.offsetWidth;
        card.classList.add(v > prev ? "up" : "down");
        setTimeout(() => card.classList.remove("up", "down"), 1600);
      }
      el.dataset.v = v;
    });
    document.querySelectorAll("[data-fx-change]").forEach(el => {
      const c = d.change_24h_pct[el.dataset.fxChange];
      el.className = "chg " + (c > 0 ? "up" : c < 0 ? "down" : "");
      el.textContent = c == null ? "24h —" : (c > 0 ? "▲ " : c < 0 ? "▼ " : "") + Math.abs(c).toFixed(2) + "% 24h";
    });
    const tot = document.getElementById("fx-total");
    if (tot) {
      const home = tot.dataset.home, dec = +tot.dataset.dec;
      let sum = 0;
      document.querySelectorAll("[data-bal][data-cur]").forEach(w => { sum += Number(w.dataset.bal) * pairRate(r, w.dataset.cur, home); });
      tot.textContent = fmt(sum, dec);
    }
    if (last && JSON.stringify(last.rates) !== JSON.stringify(r)) window.dispatchEvent(new CustomEvent("fx:update", { detail: d }));
    last = d;
  }

  async function load() {
    try {
      const res = await fetch(URL_, { headers: { Accept: "application/json" }, credentials: "same-origin" });
      if (res.ok) { const d = await res.json(); poll = d.poll_seconds || 10; apply(d); }
    } catch (e) { /* offline: keep showing the last rates */ }
    clearTimeout(timer);
    timer = setTimeout(load, (document.hidden ? 60 : poll) * 1000);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  // Keep the "updated Xs ago" label ticking between polls.
  setInterval(() => { if (last && last.age_seconds != null) { last.age_seconds += 1; renderStatus(last); } }, 1000);
  window.RDGFX = { refresh: load };
  load();
})();
