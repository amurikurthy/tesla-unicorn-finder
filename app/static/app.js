"use strict";
(() => {
  const $ = (id) => document.getElementById(id), tools = $("tools"), list = $("list");
  const said = { yes: ["Interested.", "What do you like?"], no: ["Not interested.", "What's wrong with it?"] };

  const copy = (b) => {
    const el = b.querySelector("span"), vin = b.dataset.copy;
    const pick = () => getSelection().selectAllChildren(el);
    const done = () => { el.textContent = "Copied"; setTimeout(() => { el.textContent = vin; }, 1500); };
    if (navigator.clipboard) navigator.clipboard.writeText(vin).then(done, pick); else pick();
  };

  // -- opening and shutting a car's details
  const open = (car, on) => {
    const name = car.querySelector(".expand");
    if (!name) return;
    name.setAttribute("aria-expanded", on);
    $(name.getAttribute("aria-controls")).hidden = !on;
  };
  const go = () => {  // an address ending in #c12 opens that car
    const car = /^#c\d+$/.test(location.hash) && $(location.hash.slice(1));
    if (car) { car.hidden = false; open(car, true); car.scrollIntoView({ block: "center" }); }
  };

  // -- correcting a car, right in its row
  const shut = (car) => {
    const form = car.querySelector("form.edit");
    if (!form) return;
    car.querySelectorAll("[data-cell]").forEach((cell) => {
      const old = cell.querySelector(".old");
      if (old) cell.replaceChildren(...old.childNodes);
    });
    form.remove();
    car.classList.remove("editing");
  };
  const edit = (car, focus) => {
    if (car.classList.contains("editing")) return;
    const d = JSON.parse(car.dataset.car), form = $("edit").content.firstElementChild.cloneNode(true), id = "f" + d.id;
    const head = list.querySelector("thead"), box = {};
    form.setAttribute("id", id);
    form.elements.car.value = d.id;
    form.querySelectorAll("[data-f]").forEach((label) => {
      const key = label.dataset.f, input = box[key] = label.querySelector("input, select, textarea"), v = d[key] === null ? "" : String(d[key]);
      if (input.tagName === "SELECT" && ![...input.options].some((o) => o.value === v)) input.add(new Option(v, v));
      input.value = v;
      input.dataset.was = input.value;
    });
    open(car, true);
    car.querySelector(".more").prepend(form);
    if (head && head.offsetParent !== null) {
      car.querySelectorAll("[data-cell]").forEach((cell) => {
        if (cell.offsetParent === null) return;
        const old = document.createElement("span");
        old.className = "old";
        old.hidden = true;
        old.append(...cell.childNodes);
        cell.append(old);
        for (const key of cell.dataset.cell.split(" ")) {
          const label = form.querySelector(`[data-f="${key}"]`);
          box[key].setAttribute("form", id);
          box[key].setAttribute("aria-label", label.querySelector("span").textContent);
          cell.append(box[key]);
          label.hidden = true;
        }
      });
    }
    car.classList.add("editing");
    (box[focus] || box.price).focus();
    form.addEventListener("submit", (ev) => {
      const same = Object.values(box).filter((i) => i.value === i.dataset.was);
      if (same.length === Object.keys(box).length) { ev.preventDefault(); shut(car); return; }
      same.forEach((i) => { i.disabled = true; });  // only what was changed is sent, so nothing newer from Claude is overwritten
    });
  };

  // -- interested or not
  const send = async (car, answer, form) => {
    const body = new URLSearchParams(form ? new FormData(form) : { csrf: $("why").content.querySelector("[name=csrf]").value });
    body.set("car", JSON.parse(car.dataset.car).id);
    body.set("answer", answer);
    let out;
    try { out = await (await fetch("/answer", { method: "POST", body })).json(); } catch { out = { problem: "That wasn't saved. Reload the page and try again." }; }
    if (out.problem) { alertIn(car, out.problem); return false; }
    car.dataset.answer = { yes: 0, no: 2 }[answer] ?? 1;
    car.querySelectorAll("[data-answer]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.answer === answer));
    car.classList.toggle("passed", answer === "no");
    car.querySelector(".yours").textContent = out.say;
    const d = JSON.parse(car.dataset.car);
    d.reasons = body.getAll("reasons");
    d.words = body.get("words") || "";
    car.dataset.car = JSON.stringify(d);
    count();
    return true;
  };
  const strip = (car) => car.querySelector(".whyrow")?.remove();
  const slot = (car, el) => {  // a line of its own under the row, or in the card
    strip(car);
    const row = car.querySelector("tr.row"), line = document.createElement(row ? "tr" : "div");
    line.className = "whyrow";
    if (row) { const td = document.createElement("td"); td.colSpan = row.cells.length; td.append(el); line.append(td); row.after(line); } else { line.append(el); car.querySelector(".more").before(line); }
  };
  const alertIn = (car, text) => { const p = document.createElement("p"); p.className = "notice bad"; p.setAttribute("role", "alert"); p.textContent = text; slot(car, p); };
  const ask = (car, answer) => {
    const form = $("why").content.firstElementChild.cloneNode(true), d = JSON.parse(car.dataset.car);
    form.querySelector("b").textContent = said[answer].join(" ");
    form.querySelectorAll("[name=reasons]").forEach((i) => { i.checked = d.reasons.includes(i.value); });
    form.elements.words.value = d.words;
    form.addEventListener("submit", async (ev) => { ev.preventDefault(); if (await send(car, answer, form)) strip(car); });
    form.querySelector("[data-do=undo]").addEventListener("click", async () => { if (await send(car, "")) strip(car); });
    slot(car, form);
  };

  // -- a note to yourself
  const note = (car) => {
    const form = $("note").content.firstElementChild.cloneNode(true), box = form.elements.memo;
    box.value = car.dataset.memo;
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const body = new URLSearchParams(new FormData(form)), was = box.value;
      body.set("car", JSON.parse(car.dataset.car).id);
      let out;
      try { out = await (await fetch("/note", { method: "POST", body })).json(); } catch { out = { problem: "That wasn't saved. Copy your note, reload the page and try again." }; }
      if (out.problem) {  // what was typed stays on the screen
        const p = form.querySelector("[role=alert]") || form.appendChild(document.createElement("p"));
        p.className = "notice bad"; p.setAttribute("role", "alert"); p.textContent = out.problem; box.value = was;
        return;
      }
      car.dataset.memo = out.memo;
      car.querySelectorAll("[data-do=note]").forEach((b) => { b.textContent = out.memo || "Add note"; b.title = out.memo || "Add a note"; b.classList.toggle("none", !out.memo); });
      strip(car);
    });
    form.addEventListener("keydown", (ev) => { if (ev.key === "Escape") strip(car); });
    slot(car, form);
    box.focus();
  };

  // -- sorting and filtering
  const cars = list ? [...list.querySelectorAll(".car")] : [], num = (v) => parseFloat(String(v).replace(/[$,\s]/g, "")) * (/k\s*$/i.test(v) ? 1000 : 1);
  const heads = list ? [...list.querySelectorAll("[data-sort]")] : [], TEXT = ["name", "paint", "interior", "site", "memo"], DOWN = ["mcu", "computer"];
  let down = false;
  const count = () => {
    const n = cars.filter((c) => !c.hidden).length, all = `${cars.length} car${cars.length === 1 ? "" : "s"}`;
    $("count").textContent = n === cars.length ? all : `${n} of ${all}`;
  };
  const show = () => {
    const f = Object.fromEntries(new FormData(tools)), top = num(f.price), far = num(f.miles), words = f.find.toLowerCase().split(/\s+/).filter(Boolean);
    const mine = { "": (a) => a !== "2", open: (a) => a === "1", yes: (a) => a === "0", no: (a) => a === "2", all: () => true }[f.answer];
    for (const c of cars) {
      const d = c.dataset;
      c.hidden = !c.classList.contains("editing") && !(mine(d.answer) && (f.status === "all" || (f.status === "over") === +d.status > 1) && (!f.trim || d.trim === f.trim) && (isNaN(top) || (d.price !== "" && +d.price <= top)) && (isNaN(far) || (d.miles !== "" && +d.miles <= far)) &&
        (!f.market || d.market.split("|").includes(f.market)) && words.every((w) => d.text.includes(w) || d.memo.toLowerCase().includes(w)));
    }
    const v = (c) => c.dataset[f.sort], by = (a, b) => (TEXT.includes(f.sort) ? v(a).localeCompare(v(b), undefined, { numeric: true }) : v(a) - v(b)), turn = down !== DOWN.includes(f.sort);  // the newest computer first
    [...cars].sort((a, b) => (v(a) === "") - (v(b) === "") || (turn ? by(b, a) : by(a, b))).forEach((c) => list.append(c));  // unknown always comes last
    heads.forEach((h) => { if (h.dataset.sort === f.sort) h.closest("th").setAttribute("aria-sort", down ? "descending" : "ascending"); else h.closest("th").removeAttribute("aria-sort"); });
    count();
    try { sessionStorage.setItem("tools", JSON.stringify({ ...f, down })); } catch { /* the choice just isn't kept */ }
  };

  if (tools && list) {
    try {
      const was = JSON.parse(sessionStorage.getItem("tools")) || {};
      down = was.down === true;
      for (const [k, v] of Object.entries(was)) if (tools.elements[k]) { tools.elements[k].value = v; if (tools.elements[k].selectedIndex === -1) tools.elements[k].selectedIndex = 0; }
    } catch { /* start plain */ }
    tools.addEventListener("input", (ev) => { if (ev.target.name === "sort") down = false; show(); });
    tools.addEventListener("submit", (ev) => ev.preventDefault());
    heads.forEach((h) => h.addEventListener("click", () => {
      down = tools.elements.sort.value === h.dataset.sort && !down;
      tools.elements.sort.value = h.dataset.sort;
      show();
    }));
    show();
    const more = $("more");
    more.addEventListener("click", () => more.setAttribute("aria-expanded", tools.classList.toggle("on")));

    list.addEventListener("click", async (ev) => {
      const car = ev.target.closest(".car"), hit = ev.target.closest("a, button, input, select, textarea, label");
      if (!car) return;
      if (hit?.dataset.copy) return copy(hit);
      if (hit?.dataset.do === "edit") return edit(car, hit.dataset.focus);
      if (hit?.dataset.do === "cancel") return shut(car);
      if (hit?.dataset.do === "note") return note(car);
      if (hit?.dataset.do === "close") return strip(car);
      if (hit?.dataset.answer) {
        const back = hit.getAttribute("aria-pressed") === "true", answer = back ? "" : hit.dataset.answer;
        if (await send(car, answer)) { if (back) strip(car); else ask(car, answer); }
        return;
      }
      const row = ev.target.closest("tr.row");
      if (!row || car.classList.contains("editing") || (hit ? !hit.classList.contains("expand") : String(getSelection()))) return;  // a link, a button or a text selection isn't a wish to open the car
      open(car, row.querySelector(".expand").getAttribute("aria-expanded") !== "true");
    });
    list.addEventListener("dblclick", (ev) => {
      const cell = ev.target.closest("[data-cell]");
      if (cell && !ev.target.closest("a, button, input, select")) { getSelection().removeAllRanges(); edit(cell.closest(".car"), cell.dataset.cell.split(" ").pop()); }
    });
    list.addEventListener("keydown", (ev) => { const car = ev.target.closest(".editing"); if (ev.key === "Escape" && car) shut(car); });
    addEventListener("hashchange", go);
    go();
  }
  document.querySelectorAll("form[method=post]").forEach((f) => f.addEventListener("submit", (ev) => {
    const b = ev.submitter;
    if (b && !ev.defaultPrevented) setTimeout(() => { b.disabled = true; }, 0);
  }));
})();
