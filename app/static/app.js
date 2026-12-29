"use strict";
(() => {
  const tools = document.getElementById("tools"), list = document.getElementById("list");
  if (tools && list) {
    const cars = [...list.querySelectorAll(".car")], num = (v) => parseFloat(String(v).replace(/[$,\s]/g, ""));
    const show = () => {
      const f = Object.fromEntries(new FormData(tools)), top = num(f.price), far = num(f.miles), words = f.find.toLowerCase().split(/\s+/).filter(Boolean);
      let n = 0;
      for (const c of cars) {
        const d = c.dataset;
        c.hidden = !((!f.trim || d.trim === f.trim) && (isNaN(top) || (d.price !== "" && +d.price <= top)) && (isNaN(far) || (d.miles !== "" && +d.miles <= far)) &&
          (!f.market || d.market.split("|").includes(f.market)) &&
          words.every((w) => d.text.includes(w)));
        if (!c.hidden) n++;
      }
      const v = (c) => (c.dataset[f.sort] === "" ? Infinity : +c.dataset[f.sort]);
      [...cars].sort((a, b) => (v(a) === v(b) ? 0 : v(a) - v(b))).forEach((c) => list.append(c));
      document.getElementById("count").textContent = n === cars.length ? `${n} cars` : `${n} of ${cars.length} cars`;
    };
    tools.addEventListener("input", show);
    tools.addEventListener("submit", (ev) => ev.preventDefault());
    show();
  }
  document.querySelectorAll("[data-copy]").forEach((b) => { const was = b.textContent; b.addEventListener("click", async () => {
    const el = document.getElementById(b.dataset.copy);
    try { await navigator.clipboard.writeText(el.textContent); b.textContent = "Copied"; } catch {
      getSelection().selectAllChildren(el); b.textContent = "Selected, now copy it";
    }
    setTimeout(() => { b.textContent = was; }, 2500);
  }); });
  document.querySelectorAll("form").forEach((f) => f.addEventListener("submit", (ev) => {
    const b = ev.submitter;
    if (f.method === "post" && b && !ev.defaultPrevented) setTimeout(() => { b.disabled = true; }, 0);
  }));
})();
