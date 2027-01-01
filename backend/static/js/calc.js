/* Landing page rate calculator. Rates come from /api/v1/rates/ and refresh every few seconds. */
(function () {
  var box = document.querySelector("[data-calc]");
  if (!box) return;
  var src = document.getElementById("c-src"), dst = document.getElementById("c-dst"),
      amt = document.getElementById("c-amt"), recv = document.getElementById("c-recv"),
      rateEl = document.getElementById("c-rate"), feeEl = document.getElementById("c-fee"),
      swap = document.getElementById("c-swap");
  var XB = parseFloat(box.dataset.xb) || 0, DOM = parseFloat(box.dataset.dom) || 0,
      LIMIT = parseFloat(box.dataset.limit) || 10000, markup = 0, dir = "send", poll = 5;
  var rates = {}, dp = {};
  Array.prototype.forEach.call(src.options, function (o) { rates[o.value] = parseFloat(o.dataset.rate); dp[o.value] = +o.dataset.dp; });

  function num(v) { var n = parseFloat(String(v).replace(/[^0-9.]/g, "")); return isFinite(n) ? n : 0; }
  function round(v, c) { var f = Math.pow(10, dp[c] || 0); return Math.round(v * f) / f; }
  function show(v, c) { return v > 0 ? v.toLocaleString("en-US", { maximumFractionDigits: dp[c] || 0 }) : ""; }
  function money(v, c) { return v.toLocaleString("en-US", { minimumFractionDigits: dp[c] || 0, maximumFractionDigits: dp[c] || 0 }); }
  function fr(v) { return v >= 100 ? v.toFixed(2) : v >= 1 ? v.toFixed(4) : v.toPrecision(4); }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }

  function rate() {
    var a = src.value, b = dst.value;
    if (a === b) return 1;
    return (rates[b] / rates[a]) * (1 - markup / 100);
  }

  function update() {
    var a = src.value, b = dst.value, r = rate(), pct = a === b ? DOM : XB, send, get;
    if (dir === "send") { send = num(amt.value); get = round(send * r, b); if (document.activeElement !== recv) recv.value = show(get, b); }
    else { get = num(recv.value); send = r ? round(get / r, a) : 0; if (document.activeElement !== amt) amt.value = show(send, a); }
    var fee = round(send * pct / 100, a);
    rateEl.textContent = "1 " + a + " = " + fr(r) + " " + b;
    if (send / rates[a] > LIMIT) {
      feeEl.innerHTML = '<div><span style="color:#c0392b">Above the USD ' + LIMIT.toLocaleString("en-US") + ' limit for a single transfer.</span></div>';
      return;
    }
    feeEl.innerHTML =
      "<div><span>Transfer fee (" + (pct ? pct + "%" + (a !== b ? ", international" : "") : "free at home") + ")</span><strong>" + money(fee, a) + " " + esc(a) + "</strong></div>" +
      "<div><span>Total you pay</span><strong>" + money(round(send + fee, a), a) + " " + esc(a) + "</strong></div>" +
      "<div><span>They receive</span><strong>" + money(get, b) + " " + esc(b) + "</strong></div>";
  }

  amt.addEventListener("input", function () { dir = "send"; update(); });
  recv.addEventListener("input", function () { dir = "recv"; update(); });
  src.addEventListener("change", update);
  dst.addEventListener("change", update);
  swap.addEventListener("click", function () {
    var got = num(recv.value), a = src.value;
    src.value = dst.value; dst.value = a; dir = "send";
    amt.value = got ? String(round(got, src.value)) : "1000";
    update();
  });

  function load() {
    fetch(box.dataset.url, { headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && d.rates) {
          Object.keys(d.rates).forEach(function (c) { var v = parseFloat(d.rates[c]); if (v > 0) rates[c] = v; });
          markup = parseFloat(d.markup_percent) || 0;
          poll = d.poll_seconds || poll;
          update();
        }
      })
      .catch(function () {})
      .then(function () { setTimeout(load, poll * 1000); });
  }
  update();
  load();
})();
