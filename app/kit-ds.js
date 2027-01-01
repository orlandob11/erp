/* Design System: componentes interactivos nuevos del ERP.
   Requiere kit.js (esc, toast, ERP._layers). No contiene datos de negocio ni
   llamadas de escritura; cada fabrica devuelve get/set/destroy cuando aplica. */
(function () {
  "use strict";
  const DS = window.ERP = window.ERP || {};
  const on = (el, ev, fn, bag, opts) => { el.addEventListener(ev, fn, opts); if (bag) bag.push(() => el.removeEventListener(ev, fn, opts)); };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const date = (s) => { const p = String(s || "").split("-").map(Number); const d = p.length === 3 ? new Date(p[0], p[1] - 1, p[2]) : null; return d && !isNaN(d) && iso(d) === s ? d : null; };
  const uid = (() => { let n = 0; return (p) => "ds-" + (p || "id") + "-" + (++n); })();

  /* ---------- Dialogo generico, formularios y drawers dinamicos ---------- */
  DS.modal = function (opts) {
    opts = opts || {};
    const bd = document.createElement("div");
    bd.className = "dialog-backdrop";
    const size = opts.fullscreen ? " modal-full" : opts.size === "lg" ? " modal-lg" : opts.size === "sm" ? " modal-sm" : "";
    const titleId = uid("modal-title");
    bd.innerHTML = '<section class="dialog' + size + (opts.scroll ? " modal-scroll" : "") + '" role="dialog" aria-modal="true" aria-labelledby="' + titleId + '" tabindex="-1">'
      + '<div class="modal-head"><h3 id="' + titleId + '">' + esc(opts.title || "Diálogo") + '</h3>'
      + (opts.hideClose ? "</div>" : '<button type="button" class="sheet-close modal-x" data-modal-x aria-label="Cerrar">' + icon("x") + "</button></div>")
      + '<div class="modal-body">' + (opts.bodyHTML !== undefined ? opts.bodyHTML : '<p class="dialog-msg">' + esc(opts.message || "") + "</p>") + "</div>"
      + (opts.actions && opts.actions.length ? '<div class="dialog-actions">' + opts.actions.map((a, i) => '<button type="button" class="' + esc(a.className || (a.danger ? "btn-danger" : a.primary ? "btn-primary" : "btn-ghost")) + '" data-modal-action="' + i + '"' + (a.disabled ? " disabled" : "") + ">" + esc(a.label) + "</button>").join("") + "</div>" : "");
    document.body.appendChild(bd);
    const panel = bd.querySelector(".dialog");
    let resolveResult;
    const result = new Promise((r) => { resolveResult = r; });
    const record = DS._layers.push(bd, panel, {removeOnClose: true, outside: opts.outside !== false,
      escape: opts.escape !== false, initialFocus: opts.initialFocus, onClose: (v) => { resolveResult(v); if (opts.onClose) opts.onClose(v); }});
    const close = (v) => DS._layers.close(record, v);
    bd.addEventListener("click", (e) => { if (e.target === bd && opts.outside !== false && DS._layers.top() === record) close(null); });
    const x = panel.querySelector("[data-modal-x]");
    if (x) x.addEventListener("click", () => close(null));
    panel.querySelectorAll("[data-modal-action]").forEach((b) => b.addEventListener("click", () => {
      const a = opts.actions[+b.dataset.modalAction];
      if (a.onClick) { if (a.onClick(close, panel) === false) return; }
      if (a.keepOpen !== true) close(a.value !== undefined ? a.value : true);
    }));
    if (opts.onMount) opts.onMount(panel, close);
    return {close, result, el: panel};
  };
  DS.drawer = function (opts) {
    opts = opts || {};
    const bd = document.createElement("div");
    bd.className = "drawer-backdrop" + (opts.modal ? "" : " drawer-nonmodal");
    const side = opts.side === "left" ? "left" : "right";
    const actions = Array.isArray(opts.actions) ? opts.actions : [];
    const actionsHTML = actions.map((a, i) => '<button type="button" class="' + esc(a.className || (a.danger ? "btn-danger" : a.primary ? "btn-primary" : "btn-ghost")) + '" data-drawer-action="' + i + '"' + (a.disabled ? " disabled" : "") + ">" + esc(a.label) + "</button>").join("");
    const footerHTML = opts.footerHTML !== undefined ? String(opts.footerHTML || "") : actionsHTML;
    const hasFooter = !!footerHTML || actions.length > 0;
    bd.innerHTML = '<aside class="drawer ' + side + (hasFooter ? " has-footer" : "") + '" role="dialog" aria-modal="' + (opts.modal ? "true" : "false") + '" aria-label="' + esc(opts.title || "Panel") + '" tabindex="-1">'
      + '<div class="modal-head"><h3>' + esc(opts.title || "Panel") + '</h3><button type="button" class="sheet-close modal-x" data-drawer-x aria-label="Cerrar">' + icon("x") + "</button></div>"
      + '<div class="drawer-body">' + (opts.bodyHTML || "") + "</div>"
      + (hasFooter ? '<div class="drawer-footer" role="group" aria-label="Acciones del panel">' + footerHTML + "</div>" : "")
      + "</aside>";
    document.body.appendChild(bd);
    const panel = bd.querySelector(".drawer");
    let resolveResult; const result = new Promise((r) => { resolveResult = r; });
    const record = DS._layers.push(bd, panel, {modal: !!opts.modal, removeOnClose: true, outside: opts.outside !== false,
      onClose: (v) => { resolveResult(v); if (opts.onClose) opts.onClose(v); }});
    const close = (v) => DS._layers.close(record, v);
    bd.addEventListener("click", (e) => { if (e.target === bd && opts.outside !== false && DS._layers.top() === record) close(null); });
    panel.querySelector("[data-drawer-x]").addEventListener("click", () => close(null));
    panel.querySelectorAll("[data-drawer-action]").forEach((b) => b.addEventListener("click", () => {
      const a = actions[+b.dataset.drawerAction];
      if (!a) return;
      if (a.onClick) { if (a.onClick(close, panel) === false) return; }
      if (a.keepOpen !== true) close(a.value !== undefined ? a.value : true);
    }));
    if (opts.onMount) opts.onMount(panel, close);
    return {close, result, el: panel};
  };
  DS.recordPicker = function (opts) {
    opts = opts || {};
    const records = opts.records || [];
    const h = DS.modal({title: opts.title || "Seleccionar registro", size: "lg",
      bodyHTML: '<label>Buscar<input type="search" data-rp-q placeholder="' + esc(opts.placeholder || "Nombre o documento…") + '" autofocus></label><div class="record-pick-list" role="listbox" aria-label="Registros disponibles"></div>',
      actions: [{label: "Cancelar", value: null}]});
    const list = h.el.querySelector(".record-pick-list"), q = h.el.querySelector("[data-rp-q]");
    function render() {
      const needle = q.value.trim().toLowerCase();
      const rows = records.filter((r) => !needle || (r.label + " " + (r.meta || "")).toLowerCase().includes(needle));
      list.innerHTML = rows.length ? rows.map((r) => '<button type="button" class="item record-pick" role="option" aria-selected="false" data-rp="' + esc(r.id) + '"><span class="item-main"><span class="item-title">' + esc(r.label) + '</span><span class="item-meta">' + esc(r.meta || "") + "</span></span></button>").join("") : '<div class="empty" role="status">Sin resultados para este filtro.</div>';
      list.querySelectorAll("[data-rp]").forEach((b) => b.addEventListener("click", () => {
        const r = records.find((x) => String(x.id) === b.dataset.rp);
        h.close(r || null); if (r && opts.onSelect) opts.onSelect(r);
      }));
    }
    q.addEventListener("input", render); render();
    return h;
  };

  /* ---------- Combobox/autocomplete accesible ---------- */
  DS.combobox = function (input, opts) {
    opts = opts || {};
    if (input._erpCombobox) input._erpCombobox.destroy();
    const bag = [], wrap = document.createElement("div"), listId = uid("cb-list"), optPrefix = uid("cb-opt");
    wrap.className = "cb-wrap";
    input.parentNode.insertBefore(wrap, input); wrap.appendChild(input);
    input.setAttribute("role", "combobox"); input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false"); input.setAttribute("aria-controls", listId);
    input.setAttribute("aria-haspopup", "listbox"); input.autocomplete = "off";
    const list = document.createElement("div"); list.className = "cb-list hidden"; list.id = listId; list.setAttribute("role", "listbox"); wrap.appendChild(list);
    let values = [], active = -1, open = false;
    const optsFor = () => (typeof opts.options === "function" ? opts.options(input.value) : opts.options || []);
    function syncActive(focus) {
      list.querySelectorAll("[data-cb]").forEach((b, i) => {
        b.classList.toggle("sel", i === active); b.setAttribute("aria-selected", String(i === active));
        if (i === active) b.scrollIntoView({block: "nearest"});
      });
      const cur = list.querySelector('[data-cb="' + active + '"]');
      if (active >= 0 && cur) input.setAttribute("aria-activedescendant", cur.id);
      else input.removeAttribute("aria-activedescendant");
    }
    function close() {
      open = false; active = -1; list.classList.add("hidden");
      input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant");
    }
    function choose(i) {
      if (!values[i]) return;
      const v = typeof values[i] === "string" ? values[i] : values[i].value;
      input.value = v; close(); input.dispatchEvent(new Event("change", {bubbles: true}));
      if (opts.onSelect) opts.onSelect(values[i]);
    }
    function render() {
      const q = input.value.trim().toLowerCase();
      values = optsFor().filter((o) => !q || String(typeof o === "string" ? o : o.label || o.value).toLowerCase().includes(q)).slice(0, opts.max || 30);
      active = values.length ? 0 : -1;
      list.innerHTML = values.length ? values.map((o, i) => {
        const label = typeof o === "string" ? o : o.label || o.value;
        return '<button type="button" id="' + optPrefix + "-" + i + '" role="option" aria-selected="' + (i === active) + '" class="cb-option' + (i === active ? " sel" : "") + '" data-cb="' + i + '" tabindex="-1">' + esc(label) + "</button>";
      }).join("") : '<div class="cb-empty" role="status">Sin coincidencias</div>';
      list.querySelectorAll("[data-cb]").forEach((b) => on(b, "pointerdown", (e) => { e.preventDefault(); choose(+b.dataset.cb); }));
      list.classList.remove("hidden"); input.setAttribute("aria-expanded", "true"); open = true;
      syncActive();
    }
    on(input, "input", render, bag); on(input, "focus", render, bag);
    on(input, "keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault(); if (!open) render();
        if (!values.length) return;
        active = e.key === "ArrowDown" ? (active + 1) % values.length : (active <= 0 ? values.length - 1 : active - 1);
        syncActive();
      } else if (e.key === "Enter" && open && active >= 0) { e.preventDefault(); choose(active); }
      else if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); close(); }
      else if (e.key === "Tab") close();
    }, bag);
    on(document, "pointerdown", (e) => { if (!wrap.contains(e.target)) close(); }, bag, true);
    const api = {close, refresh: render, destroy: () => {
      bag.splice(0).forEach((f) => f());
      input.removeAttribute("role"); input.removeAttribute("aria-autocomplete"); input.removeAttribute("aria-expanded");
      input.removeAttribute("aria-controls"); input.removeAttribute("aria-haspopup"); input.removeAttribute("aria-activedescendant");
      if (input._erpCombobox === api) input._erpCombobox = null;
      list.remove(); wrap.replaceWith(input);
    }};
    input._erpCombobox = api;
    return api;
  };

  /* ---------- Entradas numericas con limites y formato ---------- */
  DS.decimalInput = function (input, opts) {
    opts = opts || {};
    const decimals = opts.decimals === undefined ? 2 : opts.decimals;
    function number() { const n = parseFloat(String(input.value).replace(/,/g, "")); return isNaN(n) ? null : n; }
    function format() {
      const n = number(); if (n === null) { input.value = ""; return; }
      const v = clamp(n, opts.min === undefined ? -Infinity : opts.min, opts.max === undefined ? Infinity : opts.max);
      input.value = v.toLocaleString("en-US", {minimumFractionDigits: decimals, maximumFractionDigits: decimals});
      input.dispatchEvent(new Event("change", {bubbles: true}));
    }
    const onBlur = () => format();
    const onInput = () => { if (opts.live && opts.onChange) opts.onChange(number()); };
    input.inputMode = "decimal"; input.addEventListener("blur", onBlur); input.addEventListener("input", onInput);
    return {get: number, set: (v) => { input.value = v; format(); }, destroy: () => { input.removeEventListener("blur", onBlur); input.removeEventListener("input", onInput); }};
  };

  /* ---------- Sliders simple y doble ---------- */
  function sliderBase(el, opts, dual) {
    opts = opts || {};
    const bag = [], clean = [];
    const min = +opts.min || 0, max = opts.max === undefined ? 100 : +opts.max, step = +opts.step || 1;
    let a = opts.value === undefined ? min : +opts.value, b = opts.value2 === undefined ? max : +opts.value2;
    el.classList.add("ds-slider"); el.innerHTML = "";
    const inputs = dual ? [a, b] : [a];
    const ranges = inputs.map((v, i) => {
      const r = document.createElement("input"); r.type = "range"; r.min = min; r.max = max; r.step = step; r.value = v;
      r.setAttribute("aria-label", dual ? (i ? "Valor máximo" : "Valor mínimo") : (opts.label || "Valor"));
      r.disabled = !!opts.disabled; el.appendChild(r); return r;
    });
    const nums = inputs.map((v, i) => {
      const n = document.createElement("input"); n.type = "number"; n.min = min; n.max = max; n.step = step; n.value = v;
      n.className = "slider-number"; n.setAttribute("aria-label", dual ? (i ? "Máximo numérico" : "Mínimo numérico") : "Valor numérico");
      n.disabled = !!opts.disabled; el.appendChild(n); return n;
    });
    const tip = document.createElement("output"); tip.className = "range-tooltip"; tip.setAttribute("aria-hidden", "true"); el.appendChild(tip);
    if (opts.marks) {
      const marks = document.createElement("div"); marks.className = "range-marks";
      const list = Array.isArray(opts.marks) ? opts.marks : [min, max];
      marks.innerHTML = list.map((m) => '<button type="button" data-mark="' + m + '">' + esc(m) + "</button>").join("");
      el.appendChild(marks); marks.querySelectorAll("[data-mark]").forEach((btn) => on(btn, "click", () => { set(+btn.dataset.mark, dual ? b : undefined); }, bag));
    }
    function values() { return dual ? [+ranges[0].value, +ranges[1].value] : +ranges[0].value; }
    function sync(fire) {
      let x = +ranges[0].value;
      if (dual) {
        let y = +ranges[1].value;
        if (x > y) { if (document.activeElement === ranges[0] || document.activeElement === nums[0]) x = y; else y = x; ranges[0].value = x; ranges[1].value = y; }
        nums[1].value = y;
      }
      nums[0].value = x;
      ranges.forEach((r) => r.style.setProperty("--fill", ((+r.value - min) / Math.max(1, max - min) * 100) + "%"));
      tip.textContent = dual ? x + " – " + ranges[1].value : String(x);
      if (fire && opts.onChange) opts.onChange(values());
    }
    function set(v, v2) {
      ranges[0].value = clamp(v, min, max);
      if (dual) ranges[1].value = clamp(v2 === undefined ? ranges[1].value : v2, min, max);
      sync(true);
    }
    ranges.forEach((r, i) => {
      on(r, "input", () => sync(true), bag);
      on(r, "pointerdown", () => tip.classList.add("show"), bag); on(r, "pointerup", () => tip.classList.remove("show"), bag);
      on(r, "focus", () => tip.classList.add("show"), bag); on(r, "blur", () => tip.classList.remove("show"), bag);
    });
    nums.forEach((n, i) => on(n, "change", () => {
      const v = clamp(+n.value || min, min, max); if (dual) set(i ? ranges[0].value : v, i ? v : ranges[1].value); else set(v);
    }, bag));
    sync(false);
    const api = {get: values, set, el, destroy: () => { bag.forEach((f) => f()); clean.forEach((f) => f()); el.innerHTML = ""; }};
    return api;
  }
  DS.slider = (el, opts) => sliderBase(el, opts, false);
  DS.rangeSlider = (el, opts) => sliderBase(el, opts, true);

  /* ---------- Calendario, date picker y rango ---------- */
  DS.calendar = function (el, opts) {
    opts = opts || {};
    const bag = [], today = new Date(); today.setHours(0, 0, 0, 0);
    let cursor = date(opts.value) || date(opts.value2) || today;
    let start = opts.value || "", end = opts.value2 || "";
    const range = opts.mode === "range";
    let destroyed = false;
    function pick(s) {
      let payload;
      if (!range) { start = s; payload = s; }
      else if (!start || (start && end)) { start = s; end = ""; payload = {start, end, complete: false}; }
      else if (s < start) { end = start; start = s; payload = {start, end, complete: true}; }
      else { end = s; payload = {start, end, complete: true}; }
      render();
      if (opts.onChange) opts.onChange(payload);
    }
    function render() {
      if (destroyed) return;
      bag.splice(0).forEach((f) => f());
      const y = cursor.getFullYear(), m = cursor.getMonth(), first = new Date(y, m, 1), offset = (first.getDay() + 6) % 7, days = new Date(y, m + 1, 0).getDate();
      const month = first.toLocaleDateString("es", {month: "long", year: "numeric"});
      const cells = [];
      for (let i = 0; i < offset; i++) cells.push('<span class="cal-day empty" role="gridcell" aria-hidden="true"></span>');
      for (let d = 1; d <= days; d++) {
        const s = iso(new Date(y, m, d)), dis = (opts.min && s < opts.min) || (opts.max && s > opts.max);
        const between = range && start && end && s > start && s < end;
        cells.push('<button type="button" role="gridcell" class="cal-day' + (s === iso(today) ? " today" : "") + (s === start || (range && s === end) ? " selected" : "") + (between ? " in-range" : "") + '" data-day="' + s + '" aria-label="' + s + '" aria-selected="' + (s === start || (range && s === end)) + '"' + (dis ? " disabled" : "") + ">" + d + "</button>");
      }
      while (cells.length % 7) cells.push('<span class="cal-day empty" role="gridcell" aria-hidden="true"></span>');
      let html = '<div class="cal-head"><button type="button" class="cal-nav" data-cal-nav="-1" aria-label="Mes anterior">‹</button><strong class="cal-title" aria-live="polite">' + esc(month) + '</strong><button type="button" class="cal-nav" data-cal-nav="1" aria-label="Mes siguiente">›</button></div><div class="cal-grid" role="grid" aria-label="' + esc(month) + '">';
      html += '<div class="cal-row" role="row" style="display:contents">' + ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"].map((d) => '<span class="cal-dow" role="columnheader" aria-label="' + d + '">' + d + "</span>").join("") + "</div>";
      for (let i = 0; i < cells.length; i += 7) html += '<div class="cal-row" role="row" style="display:contents">' + cells.slice(i, i + 7).join("") + "</div>";
      html += '</div><div class="cal-foot"><button type="button" class="btn-ghost btn-sm" data-cal-today>Hoy</button><output class="cal-selection" aria-live="polite">' + esc(range ? (start || "Desde") + (end ? " → " + end : start ? " → elige hasta" : "") : start || "Sin fecha") + '</output><button type="button" class="btn-ghost btn-sm" data-cal-clear>Limpiar</button></div>';
      el.innerHTML = html; el.classList.add("cal-pop", "cal-inline");
      el.querySelectorAll("[data-cal-nav]").forEach((b) => on(b, "click", () => { cursor = new Date(y, m + +b.dataset.calNav, 1); render(); }, bag));
      el.querySelectorAll("[data-day]").forEach((b) => {
        on(b, "click", () => pick(b.dataset.day), bag);
        on(b, "keydown", (e) => {
          const delta = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7}[e.key];
          if (!delta) return; e.preventDefault();
          const d = date(b.dataset.day); d.setDate(d.getDate() + delta); const s = iso(d);
          if ((opts.min && s < opts.min) || (opts.max && s > opts.max)) return;
          if (d.getMonth() !== m) { cursor = new Date(d.getFullYear(), d.getMonth(), 1); render(); }
          const next = el.querySelector('[data-day="' + s + '"]'); if (next) next.focus();
        }, bag);
      });
      const t = el.querySelector("[data-cal-today]"); if (t) on(t, "click", () => pick(iso(today)), bag);
      const c = el.querySelector("[data-cal-clear]"); if (c) on(c, "click", () => {
        start = ""; end = "";
        render();
        if (opts.onChange) opts.onChange(range ? {start: "", end: "", complete: false} : "");
      }, bag);
    }
    render();
    return {get: () => range ? {start, end} : start, set: (v, v2) => { start = v || ""; end = v2 || ""; if (date(start)) cursor = date(start); render(); }, destroy: () => { destroyed = true; bag.splice(0).forEach((f) => f()); el.innerHTML = ""; }};
  };
  DS.datePicker = function (input, opts) {
    opts = opts || {};
    let cal = null, pop = null, outside = null, outsideTimer = null;
    function close(restoreFocus) {
      if (!pop) return;
      const hadFocus = pop.contains(document.activeElement);
      if (outside) { document.removeEventListener("pointerdown", outside, true); outside = null; }
      clearTimeout(outsideTimer); outsideTimer = null;
      if (cal) { cal.destroy(); cal = null; }
      if (pop.parentNode) pop.remove();
      pop = null;
      input.setAttribute("aria-expanded", "false");
      if (restoreFocus && (hadFocus || document.activeElement === document.body)) input.focus();
    }
    function open(focusDay) {
      if (pop) { close(false); return; }
      pop = document.createElement("div"); pop.className = "cal-anchor"; document.body.appendChild(pop);
      cal = DS.calendar(pop, {value: input.value, min: opts.min, max: opts.max, onChange: (s) => {
        input.value = s; input.dispatchEvent(new Event("change", {bubbles: true}));
        close(true); if (opts.onChange) opts.onChange(s);
      }});
      const r = input.getBoundingClientRect(), w = Math.min(340, window.innerWidth - 16);
      pop.style.width = w + "px"; pop.style.left = clamp(r.left, 8, window.innerWidth - w - 8) + "px";
      pop.style.top = Math.min(r.bottom + 6, window.innerHeight - pop.offsetHeight - 8) + "px";
      input.setAttribute("aria-expanded", "true");
      outside = (e) => { if (pop && !pop.contains(e.target) && e.target !== input) close(false); };
      outsideTimer = setTimeout(() => {
        outsideTimer = null;
        if (pop && outside) document.addEventListener("pointerdown", outside, true);
      }, 0);
      pop.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); }
      });
      if (focusDay) {
        const first = pop.querySelector(".cal-day.selected:not(:disabled), .cal-day.today:not(:disabled), .cal-day[data-day]:not(:disabled)");
        if (first) first.focus();
      }
    }
    input.setAttribute("role", "combobox"); input.setAttribute("aria-expanded", "false"); input.setAttribute("aria-haspopup", "dialog");
    const onClick = () => open(false);
    const onKey = (e) => {
      if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown") { e.preventDefault(); open(true); }
      else if (e.key === "Escape" && pop) { e.preventDefault(); e.stopPropagation(); close(true); }
    };
    input.addEventListener("click", onClick);
    input.addEventListener("keydown", onKey);
    return {open, close: () => close(true), destroy: () => {
      close(false);
      input.removeEventListener("click", onClick); input.removeEventListener("keydown", onKey);
      input.removeAttribute("role"); input.removeAttribute("aria-expanded"); input.removeAttribute("aria-haspopup");
    }};
  };
  DS.dateRange = function (fromInput, toInput, opts) {
    opts = opts || {};
    const a = DS.datePicker(fromInput, {onChange: (s) => { if (toInput.value && s > toInput.value) toInput.value = s; if (opts.onChange) opts.onChange({start: fromInput.value, end: toInput.value}); }});
    const b = DS.datePicker(toInput, {onChange: (s) => { if (fromInput.value && s < fromInput.value) fromInput.value = s; if (opts.onChange) opts.onChange({start: fromInput.value, end: toInput.value}); }});
    return {close: () => { a.close(); b.close(); }, destroy: () => { a.destroy(); b.destroy(); }};
  };

  /* ---------- Acordeon, tabs y paginador ---------- */
  DS.accordion = function (el, opts) {
    opts = opts || {}; const items = opts.items || [], base = uid("acc");
    el.classList.add("accordion");
    el.innerHTML = items.map((it, i) => '<section class="acc-item"><h3><button type="button" id="' + base + '-h-' + i + '" class="acc-trigger" aria-controls="' + base + '-p-' + i + '" aria-expanded="' + (!!it.open) + '" data-acc="' + i + '"><span>' + esc(it.title) + '</span><span aria-hidden="true">⌄</span></button></h3><div class="acc-panel' + (it.open ? "" : " hidden") + '" id="' + base + '-p-' + i + '" role="region" aria-labelledby="' + base + '-h-' + i + '" data-acc-panel="' + i + '">' + (it.html || "<p>" + esc(it.content || "") + "</p>") + "</div></section>").join("");
    const click = (e) => {
      const b = e.target.closest("[data-acc]"); if (!b || !el.contains(b)) return;
      const i = b.dataset.acc, panel = el.querySelector('[data-acc-panel="' + i + '"]'), willOpen = panel.classList.contains("hidden");
      if (opts.single) el.querySelectorAll(".acc-panel").forEach((p) => p.classList.add("hidden")), el.querySelectorAll(".acc-trigger").forEach((t) => t.setAttribute("aria-expanded", "false"));
      panel.classList.toggle("hidden", !willOpen); b.setAttribute("aria-expanded", String(willOpen));
      if (opts.onChange) opts.onChange(+i, willOpen);
    };
    el.addEventListener("click", click);
    return {destroy: () => { el.removeEventListener("click", click); el.innerHTML = ""; }};
  };
  DS.tabs = function (el, opts) {
    opts = opts || {}; const items = opts.items || [], base = uid("tabs"); let active = opts.active || (items[0] && items[0].id);
    const bag = [];
    function render() {
      bag.splice(0).forEach((f) => f());
      el.innerHTML = '<div class="ds-tabs" role="tablist">' + items.map((t) => '<button type="button" role="tab" id="' + base + '-tab-' + esc(t.id) + '" aria-selected="' + (t.id === active) + '" aria-controls="' + base + '-panel-' + esc(t.id) + '" tabindex="' + (t.id === active ? 0 : -1) + '" data-tab="' + esc(t.id) + '" class="' + (t.id === active ? "active" : "") + '">' + esc(t.label) + (t.count !== undefined ? ' <span class="badge">' + esc(t.count) + "</span>" : "") + "</button>").join("") + "</div>"
        + items.map((t) => '<section role="tabpanel" id="' + base + '-panel-' + esc(t.id) + '" aria-labelledby="' + base + '-tab-' + esc(t.id) + '" class="ds-tab-panel' + (t.id === active ? "" : " hidden") + '" tabindex="0">' + (t.html || "") + "</section>").join("");
      el.querySelectorAll("[data-tab]").forEach((b) => {
        on(b, "click", () => { active = b.dataset.tab; if (opts.onChange) opts.onChange(active); render(); }, bag);
        on(b, "keydown", (e) => {
          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return; e.preventDefault();
          const bs = Array.from(el.querySelectorAll("[data-tab]")), i = bs.indexOf(b);
          const n = e.key === "Home" ? 0 : e.key === "End" ? bs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + bs.length) % bs.length;
          active = bs[n].dataset.tab; if (opts.onChange) opts.onChange(active); render(); el.querySelectorAll("[data-tab]")[n].focus();
        }, bag);
      });
    }
    render(); return {get: () => active, set: (id) => { active = id; render(); }, destroy: () => { bag.forEach((f) => f()); el.innerHTML = ""; }};
  };
  DS.paginator = function (el, opts) {
    opts = opts || {}; let page = opts.page || 1, total = opts.total || 0, size = opts.pageSize || 10;
    const bag = [];
    function render() {
      bag.splice(0).forEach((f) => f());
      const pages = Math.max(1, Math.ceil(total / size)); page = clamp(page, 1, pages);
      el.className = "pager-row"; el.innerHTML = '<button type="button" class="btn-ghost btn-sm" data-page="prev"' + (page <= 1 ? " disabled" : "") + '>← Anterior</button><span class="pager-info">Página ' + page + " de " + pages + " · " + total + ' registros</span><button type="button" class="btn-ghost btn-sm" data-page="next"' + (page >= pages ? " disabled" : "") + ">Siguiente →</button>";
      el.querySelectorAll("[data-page]").forEach((b) => on(b, "click", () => { page += b.dataset.page === "next" ? 1 : -1; if (opts.onChange) opts.onChange(page); render(); }, bag));
    }
    render(); return {set: (p, t, s) => { page = p || page; if (t !== undefined) total = t; if (s) size = s; render(); }, get: () => page, destroy: () => { bag.forEach((f) => f()); el.innerHTML = ""; }};
  };

  /* ---------- Archivos: drop local, preview y limpieza de object URLs ---------- */
  DS.fileDrop = function (el, opts) {
    opts = opts || {}; const bag = [], previewBag = [], files = [];
    el.className = "file-drop"; el.innerHTML = '<input type="file" class="hidden" data-file-input' + (opts.multiple ? " multiple" : "") + (opts.accept ? ' accept="' + esc(opts.accept) + '"' : "") + '><button type="button" class="drop-zone" data-drop><strong>' + esc(opts.label || "Arrastra archivos o pulsa para elegir") + '</strong><span class="hint">Demo local: no se envía ningún archivo.</span></button><div class="file-preview"></div>';
    const input = el.querySelector("[data-file-input]"), zone = el.querySelector("[data-drop]"), preview = el.querySelector(".file-preview");
    function add(list) {
      Array.from(list || []).slice(0, opts.max || 6).forEach((f) => { if (files.length < (opts.max || 6)) files.push({file: f, url: f.type.startsWith("image/") ? URL.createObjectURL(f) : ""}); });
      render();
    }
    function render() {
      previewBag.splice(0).forEach((f) => f());
      preview.innerHTML = files.map((x, i) => '<div class="file-chip">' + (x.url ? '<img src="' + x.url + '" alt="Vista previa de ' + esc(x.file.name) + '">' : '<span class="file-kind">' + icon("file") + "</span>") + '<span class="file-meta">' + esc(x.file.name) + "<small>" + Math.ceil(x.file.size / 1024) + ' KB</small></span><button type="button" class="icon-btn" data-file-rm="' + i + '" aria-label="Quitar ' + esc(x.file.name) + '">' + icon("x") + "</button></div>").join("");
      preview.querySelectorAll("[data-file-rm]").forEach((b) => on(b, "click", () => { const x = files.splice(+b.dataset.fileRm, 1)[0]; if (x.url) URL.revokeObjectURL(x.url); render(); }, previewBag));
      if (opts.onChange) opts.onChange(files.map((x) => x.file));
    }
    on(zone, "click", () => input.click(), bag); on(input, "change", () => { add(input.files); input.value = ""; }, bag);
    ["dragenter", "dragover"].forEach((ev) => on(zone, ev, (e) => { e.preventDefault(); zone.classList.add("over"); }, bag));
    ["dragleave", "drop"].forEach((ev) => on(zone, ev, (e) => { e.preventDefault(); zone.classList.remove("over"); }, bag));
    on(zone, "drop", (e) => add(e.dataTransfer.files), bag);
    /* zone es un <button>: Enter/Espacio ya disparan click de forma nativa. */
    return {get: () => files.map((x) => x.file), clear: () => { files.splice(0).forEach((x) => { if (x.url) URL.revokeObjectURL(x.url); }); render(); }, destroy: () => { bag.concat(previewBag).forEach((f) => f()); files.forEach((x) => { if (x.url) URL.revokeObjectURL(x.url); }); el.innerHTML = ""; }};
  };

  /* ---------- Color picker: HEX/RGB/HSL/alpha, historial temporal ---------- */
  function rgbHex(r, g, b) { return "#" + [r, g, b].map((v) => clamp(Math.round(v), 0, 255).toString(16).padStart(2, "0")).join(""); }
  function hexRgb(h) { const m = String(h).match(/^#?([0-9a-f]{6})([0-9a-f]{2})?$/i); return m ? [parseInt(m[1].slice(0, 2), 16), parseInt(m[1].slice(2, 4), 16), parseInt(m[1].slice(4, 6), 16), m[2] ? parseInt(m[2], 16) / 255 : 1] : null; }
  function rgbHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255; const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn, l = (mx + mn) / 2;
    let h = 0, s = d ? d / (1 - Math.abs(2 * l - 1)) : 0;
    if (d) { if (mx === r) h = ((g - b) / d + (g < b ? 6 : 0)); else if (mx === g) h = (b - r) / d + 2; else h = (r - g) / d + 4; h *= 60; }
    return [Math.round(h), Math.round(s * 100), Math.round(l * 100)];
  }
  function hslRgb(h, s, l) {
    h = ((+h % 360) + 360) % 360; s = clamp(+s, 0, 100) / 100; l = clamp(+l, 0, 100) / 100;
    const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs((h / 60) % 2 - 1)), m = l - c / 2;
    const p = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
    return p.map((v) => Math.round((v + m) * 255));
  }
  DS.createColorPicker = function (el, opts) {
    opts = opts || {}; const bag = [], history = [];
    let rgba = hexRgb(opts.value) || [15, 118, 110, 1]; const initial = rgba.slice();
    const swatches = opts.swatches || ["#0f766e", "#0b5f59", "#14b8a6", "#15803d", "#b45309", "#b91c1c", "#0369a1", "#16201d", "#5b6b66", "#ffffff"];
    el.className = "ds-color-picker"; el.innerHTML = '<div class="cp-main"><span class="cp-preview" aria-label="Vista previa del color"></span><input type="color" class="cp-native" aria-label="Selector visual de color"><div class="cp-fields"><label>HEX<input class="cp-hex" spellcheck="false" maxlength="9"></label><label>RGB<input class="cp-rgb" spellcheck="false" aria-label="RGB, por ejemplo 15, 118, 110"></label><label>HSL<input class="cp-hsl" spellcheck="false" aria-label="HSL, por ejemplo 174, 78%, 26%"></label></div></div>'
      + (opts.alpha === false ? "" : '<label class="cp-alpha">Alpha <output></output><input type="range" class="cp-alpha-range" min="0" max="100" step="1" aria-label="Opacidad (alpha)"></label>')
      + '<div class="cp-swatches" aria-label="Muestras predefinidas">' + swatches.map((c) => '<button type="button" class="cp-swatch" data-cp="' + c + '" style="background:' + c + '" aria-label="Elegir ' + c + '"></button>').join("") + '</div><div class="sheet-actions"><select class="cp-format" aria-label="Formato a copiar"><option value="hex">HEX</option><option value="rgb">RGB</option><option value="hsl">HSL</option></select><button type="button" class="btn-mini" data-cp-copy>Copiar</button><button type="button" class="btn-mini" data-cp-reset>Restablecer</button></div><div class="cp-history" aria-label="Historial temporal"></div>';
    const q = (s) => el.querySelector(s), native = q(".cp-native"), hex = q(".cp-hex"), rgb = q(".cp-rgb"), hsl = q(".cp-hsl"), ar = q(".cp-alpha-range");
    const values = () => {
      const h6 = rgbHex(...rgba.slice(0, 3)), a = Math.round(rgba[3] * 100) / 100;
      const hh = rgbHsl(...rgba.slice(0, 3));
      return {hex: opts.alpha === false || a === 1 ? h6 : h6 + Math.round(a * 255).toString(16).padStart(2, "0"),
        rgb: (a < 1 ? "rgba(" : "rgb(") + rgba.slice(0, 3).join(", ") + (a < 1 ? ", " + a : "") + ")",
        hsl: (a < 1 ? "hsla(" : "hsl(") + hh[0] + ", " + hh[1] + "%, " + hh[2] + "%" + (a < 1 ? ", " + a : "") + ")"};
    };
    function render(fire, skip) {
      const v = values(); native.value = rgbHex(...rgba.slice(0, 3));
      if (skip !== hex) hex.value = v.hex; if (skip !== rgb) rgb.value = rgba.slice(0, 3).join(", "); if (skip !== hsl) hsl.value = rgbHsl(...rgba.slice(0, 3)).map((x, i) => i ? x + "%" : x).join(", ");
      if (ar) { ar.value = Math.round(rgba[3] * 100); q(".cp-alpha output").textContent = ar.value + "%"; }
      q(".cp-preview").style.background = v.rgb;
      [hex, rgb, hsl].forEach((i) => i.removeAttribute("aria-invalid"));
      if (fire) {
        const detail = {hex: v.hex, rgb: v.rgb, hsl: v.hsl, rgba: rgba.slice()};
        const last = history[0]; if (last !== v.hex) history.unshift(v.hex);
        q(".cp-history").innerHTML = history.slice(0, 8).map((c) => '<button type="button" class="cp-history-item" data-history="' + c + '">' + c + "</button>").join("");
        if (opts.onChange) opts.onChange(v.hex, detail);
      }
    }
    on(native, "input", () => { rgba = hexRgb(native.value).slice(0, 3).concat(rgba[3]); render(true); }, bag);
    on(hex, "change", () => { const v = hexRgb(hex.value.trim()); if (v) { rgba = v; if (opts.alpha === false) rgba[3] = 1; render(true); } else { hex.setAttribute("aria-invalid", "true"); toast("HEX inválido. Usa #RRGGBB o #RRGGBBAA.", true); } }, bag);
    on(rgb, "change", () => { const p = rgb.value.match(/[\d.]+/g); if (p && p.length >= 3 && p.slice(0, 3).every((x) => +x <= 255)) { rgba = p.slice(0, 3).map(Number).concat(p[3] === undefined ? rgba[3] : clamp(+p[3], 0, 1)); render(true); } else rgb.setAttribute("aria-invalid", "true"); }, bag);
    on(hsl, "change", () => { const p = hsl.value.match(/[\d.]+/g); if (p && p.length >= 3) { rgba = hslRgb(+p[0], +p[1], +p[2]).concat(p[3] === undefined ? rgba[3] : clamp(+p[3], 0, 1)); render(true); } else hsl.setAttribute("aria-invalid", "true"); }, bag);
    if (ar) on(ar, "input", () => { rgba[3] = +ar.value / 100; render(true); }, bag);
    el.querySelectorAll("[data-cp]").forEach((b) => on(b, "click", () => { const a = rgba[3]; rgba = hexRgb(b.dataset.cp); rgba[3] = a; render(true); }, bag));
    on(q(".cp-history"), "click", (e) => { const b = e.target.closest("[data-history]"); if (b) { rgba = hexRgb(b.dataset.history); render(true); } }, bag);
    on(q("[data-cp-reset]"), "click", () => { rgba = initial.slice(); history.length = 0; render(true); }, bag);
    on(q("[data-cp-copy]"), "click", async () => { const v = values()[q(".cp-format").value]; try { await navigator.clipboard.writeText(v); toast("Color copiado: " + v); } catch (e) { hex.value = v; hex.select(); toast("Selecciona y copia el valor."); } }, bag);
    render(false);
    return {get: () => values().hex, detail: values, set: (v) => { const n = typeof v === "string" ? hexRgb(v) : null; if (n) { rgba = n; render(true); } }, reset: () => { rgba = initial.slice(); render(true); }, destroy: () => { bag.forEach((f) => f()); el.innerHTML = ""; }};
  };

  /* ---------- Tabla de datos generica; la 606 especializada se conserva aparte ---------- */
  DS.dataTable = function (el, opts) {
    opts = opts || {};
    let rows = (opts.rows || []).slice(), columns = (opts.columns || []).map((c) => Object.assign({}, c));
    let sortKey = "", sortDir = 1, page = 1, pageSize = opts.pageSize || 8, query = "", loading = false;
    const selected = new Set(), bag = [];
    el.classList.add("ds-table");
    function key(r) { return String(r[opts.rowKey || "id"]); }
    function filtered() {
      const q = query.trim().toLowerCase();
      let out = rows.filter((r) => !q || columns.some((c) => String(r[c.key] == null ? "" : r[c.key]).toLowerCase().includes(q)));
      if (sortKey) { const c = columns.find((x) => x.key === sortKey); out = out.slice().sort((a, b) => {
        const av = a[sortKey], bv = b[sortKey], cmp = c && c.numeric ? (+av || 0) - (+bv || 0) : String(av == null ? "" : av).localeCompare(String(bv == null ? "" : bv), "es", {numeric: true});
        return cmp * sortDir;
      }); }
      return out;
    }
    function render() {
      bag.splice(0).forEach((f) => f());
      const all = filtered(), pages = Math.max(1, Math.ceil(all.length / pageSize)); page = clamp(page, 1, pages);
      const visible = columns.filter((c) => !c.hidden), pageRows = all.slice((page - 1) * pageSize, page * pageSize);
      el.innerHTML = '<div class="table-toolbar"><div class="search-box"><span aria-hidden="true">⌕</span><input type="search" data-table-q value="' + esc(query) + '" placeholder="Filtrar filas…" aria-label="Filtrar filas"></div><button type="button" class="btn-ghost btn-sm" data-table-cols>Columnas</button><button type="button" class="btn-ghost btn-sm" data-table-loading>Simular carga</button></div>'
        + '<div class="table-bulk select-bar' + (selected.size ? "" : " hidden") + '"><span>' + selected.size + ' seleccionada(s)</span><button type="button" class="btn-mini" data-table-bulk>Acción masiva</button><button type="button" class="btn-ghost btn-sm" data-table-clear>Cancelar</button></div>'
        + '<div class="tbl-wrap' + (loading ? " table-is-loading" : "") + '"><table class="tbl"><thead><tr>' + (opts.selectable ? '<th class="c"><input type="checkbox" data-table-all aria-label="Seleccionar página"></th>' : "") + visible.map((c) => '<th' + (c.sticky ? ' class="sticky' + (c.numeric ? " num" : "") + '"' : ' class="' + (c.numeric ? "num" : "") + '"') + (c.sortable === false ? "" : ' data-sort="' + esc(c.key) + '" tabindex="0" role="button" aria-label="Ordenar por ' + esc(c.label) + '"') + (sortKey === c.key ? ' aria-sort="' + (sortDir > 0 ? "ascending" : "descending") + '"' : "") + ">" + esc(c.label) + (sortKey === c.key ? (sortDir > 0 ? " ↑" : " ↓") : "") + "</th>").join("") + (opts.rowActions ? "<th>Acciones</th>" : "") + "</tr></thead><tbody>"
        + (loading ? '<tr><td colspan="' + (visible.length + 3) + '"><div class="section-loader"><span class="spinner sm"></span> Cargando registros…</div></td></tr>' : pageRows.length ? pageRows.map((r) => '<tr data-row="' + esc(key(r)) + '"' + (selected.has(key(r)) ? ' class="selected"' : "") + ">" + (opts.selectable ? '<td class="c"><input type="checkbox" data-table-select="' + esc(key(r)) + '"' + (selected.has(key(r)) ? " checked" : "") + ' aria-label="Seleccionar fila"></td>' : "") + visible.map((c) => '<td' + (c.sticky ? ' class="sticky' + (c.numeric ? " num" : "") + '"' : ' class="' + (c.numeric ? "num" : "") + '"') + ' data-label="' + esc(c.label) + '">' + (c.render ? c.render(r) : esc(r[c.key])) + "</td>").join("") + (opts.rowActions ? '<td><button type="button" class="btn-mini" data-table-action="' + esc(key(r)) + '">Acciones</button></td>' : "") + "</tr>").join("") : '<tr><td colspan="' + (visible.length + 3) + '"><div class="empty">' + esc(opts.emptyText || "Sin resultados para este filtro.") + "</div></td></tr>") + "</tbody></table></div>"
        + '<div class="pager-row"><button type="button" class="btn-ghost btn-sm" data-table-page="-1"' + (page <= 1 ? " disabled" : "") + '>← Anterior</button><span class="pager-info">' + (all.length ? (page - 1) * pageSize + 1 + "–" + Math.min(page * pageSize, all.length) + " de " + all.length : "0 registros") + '</span><button type="button" class="btn-ghost btn-sm" data-table-page="1"' + (page >= pages ? " disabled" : "") + ">Siguiente →</button></div>";
      const q = el.querySelector("[data-table-q]"); on(q, "input", () => { query = q.value; page = 1; render(); const nq = el.querySelector("[data-table-q]"); nq.focus(); nq.setSelectionRange(query.length, query.length); }, bag);
      el.querySelectorAll("[data-sort]").forEach((th) => {
        const act = () => { const k = th.dataset.sort; if (sortKey === k) sortDir *= -1; else { sortKey = k; sortDir = 1; } render(); };
        on(th, "click", act, bag); on(th, "keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); act(); } }, bag);
      });
      el.querySelectorAll("[data-table-select]").forEach((c) => on(c, "change", () => { if (c.checked) selected.add(c.dataset.tableSelect); else selected.delete(c.dataset.tableSelect); render(); }, bag));
      const allCb = el.querySelector("[data-table-all]"); if (allCb) on(allCb, "change", () => { pageRows.forEach((r) => { if (allCb.checked) selected.add(key(r)); else selected.delete(key(r)); }); render(); }, bag);
      el.querySelectorAll("[data-table-page]").forEach((b) => on(b, "click", () => { page += +b.dataset.tablePage; render(); }, bag));
      el.querySelectorAll("[data-table-action]").forEach((b) => on(b, "click", () => {
        const r = rows.find((x) => key(x) === b.dataset.tableAction);
        if (opts.rowActions) DS.menu(b, opts.rowActions(r));
      }, bag));
      const clear = el.querySelector("[data-table-clear]"); if (clear) on(clear, "click", () => { selected.clear(); render(); }, bag);
      const bulk = el.querySelector("[data-table-bulk]"); if (bulk) on(bulk, "click", () => { if (opts.onBulk) opts.onBulk(rows.filter((r) => selected.has(key(r)))); }, bag);
      on(el.querySelector("[data-table-cols]"), "click", (e) => {
        DS.menu(e.currentTarget, columns.map((c) => ({label: (c.hidden ? "☐ " : "✓ ") + c.label, onClick: () => { c.hidden = !c.hidden; render(); }})));
      }, bag);
      on(el.querySelector("[data-table-loading]"), "click", () => { loading = true; render(); const t = setTimeout(() => { loading = false; if (el.isConnected) render(); }, opts.loadingMs || 800); bag.push(() => clearTimeout(t)); }, bag);
    }
    render();
    return {getSelected: () => rows.filter((r) => selected.has(key(r))), getRows: () => filtered(), setRows: (r) => { rows = r.slice(); selected.clear(); page = 1; render(); }, setLoading: (v) => { loading = !!v; render(); }, refresh: render, destroy: () => { bag.forEach((f) => f()); el.innerHTML = ""; }};
  };
})();
