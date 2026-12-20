"use strict";
/* =====================================================================
   KIT UI DEL ERP — copia este archivo en el script.js de tu modulo.
   Componentes: api+carga, toast, sheets con arrastre, dialogos
   (confirmar/prompt), calendario, tab-bar dinamico y helpers de fecha.
   La sesion es la del nucleo ERP (misma cookie en este origen).
   ===================================================================== */
const API = "/erp/api/modules/mimodulo"; // <-- la de tu modulo

/* ---------- fechas ---------- */
function parseISO(iso) { const p = String(iso || "").split("-").map(Number); return p.length === 3 && p.every((n) => !isNaN(n)) ? new Date(p[0], p[1] - 1, p[2]) : null; }
function fmtDate(iso, withYear) {
  const d = parseISO(iso); if (!d) return iso || "";
  const opts = {weekday: "short", day: "numeric", month: "short"};
  if (withYear) opts.year = "numeric";
  return d.toLocaleDateString("es", opts);
}

/* ---------- indicadores de carga ----------
   - Barra superior indeterminada en cada llamada a la API.
   - Overlay con spinner si la llamada tarda mas de 350 ms. */

/* ---------- api (con indicadores) ---------- */

/* ---------- toast (con accion opcional estilo Deshacer) ----------
   toast("Guardado") | toast("Error", true) |
   toast("Gasto eliminado", {actionLabel:"Deshacer", onAction:fn, ms:6000}) */
/* Iconos planos (SVG, trazo) del kit: icon("nombre") -> <svg class="ico">… */


/* ---------- sheets (modales inferiores con arrastre para cerrar) ----------
   Convencion HTML:
     <div class="sheet-backdrop hidden" id="miSheet">
       <div class="sheet"><div class="sheet-grip"></div><h3>Titulo</h3>…</div>
     </div>
   La manija es la agarradera y el titulo. */

/* ---------- dialogos centrados (confirmar / prompt) ----------
   Requieren <div id="dialogRoot"></div> en tu HTML.
   const ok = await confirmDialog({title:"Eliminar", message:"…", danger:true});
   const txt = await promptDialog({title:"Clave", label:"Nueva clave", password:true}); */

/* ---------- accion destructiva con Deshacer (global) ----------
   Flujo: confirmar -> optimista (fuera de la UI) -> toast Deshacer 6 s ->
   al vencer se ejecuta `execute`. Si toca Deshacer se cancela y corre
   `restore`. Patron para TODO borrado del sistema (gasto, reporte, pago,
   usuario, modulo...): el toast es unico, asi que hay un Deshacer activo
   a la vez. */

/* ---------- calendario reutilizable ----------
   Uso: attachCalendars() enlaza todo input[data-calendar] (click abre el
   calendario anclado; el valor queda en ISO yyyy-mm-dd y se dispara
   "change"). O directo: openCalendar(anchorEl, {value, min, max, onPick}).
   Requiere <div id="calendarRoot"></div>. */
const CAL_DOW = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
function openCalendar(anchor, opts) {
  opts = opts || {};
  closeCalendar();
  const root = $("#calendarRoot");
  if (!root || !anchor) return;
  const today = todayISO();
  let cursor = parseISO(opts.value) || parseISO(today);
  let selected = opts.value || "";
  function render() {
    const y = cursor.getFullYear(), mo = cursor.getMonth();
    const first = new Date(y, mo, 1);
    const offset = (first.getDay() + 6) % 7; // lunes primero
    const days = new Date(y, mo + 1, 0).getDate();
    const title = first.toLocaleDateString("es", {month: "long", year: "numeric"});
    let cells = CAL_DOW.map((d) => '<span class="cal-dow">' + d + "</span>").join("");
    for (let i = 0; i < offset; i++) cells += '<button type="button" class="cal-day empty" disabled></button>';
    for (let day = 1; day <= days; day++) {
      const iso = y + "-" + String(mo + 1).padStart(2, "0") + "-" + String(day).padStart(2, "0");
      const dis = (opts.min && iso < opts.min) || (opts.max && iso > opts.max);
      cells += '<button type="button" class="cal-day' + (iso === today ? " today" : "") + (iso === selected ? " selected" : "") + '" data-day="' + iso + '"' + (dis ? " disabled" : "") + ">" + day + "</button>";
    }
    root.innerHTML = '<div class="cal-pop" role="dialog" aria-label="Calendario">' +
      '<div class="cal-head"><button type="button" class="cal-nav" data-cal="prev" aria-label="Mes anterior">‹</button>' +
      '<span class="cal-title">' + esc(title) + "</span>" +
      '<button type="button" class="cal-nav" data-cal="next" aria-label="Mes siguiente">›</button></div>' +
      '<div class="cal-grid">' + cells + "</div>" +
      '<div class="cal-foot"><button type="button" class="btn-ghost btn-sm" data-cal="today">Hoy</button>' +
      '<button type="button" class="btn-ghost btn-sm" data-cal="cancel">Cerrar</button></div></div>';
    const pop = root.firstElementChild;
    const r = anchor.getBoundingClientRect();
    const w = Math.min(320, window.innerWidth * 0.94);
    let left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    let top = r.bottom + 6;
    if (top + pop.offsetHeight > window.innerHeight - 8) top = Math.max(8, r.top - pop.offsetHeight - 6);
    pop.style.left = left + "px"; pop.style.top = top + "px";
    pop.querySelectorAll("[data-day]").forEach((b) => b.addEventListener("click", () => { closeCalendar(); if (opts.onPick) opts.onPick(b.dataset.day); }));
    pop.querySelector('[data-cal="prev"]').addEventListener("click", () => { cursor = new Date(y, mo - 1, 1); render(); });
    pop.querySelector('[data-cal="next"]').addEventListener("click", () => { cursor = new Date(y, mo + 1, 1); render(); });
    pop.querySelector('[data-cal="today"]').addEventListener("click", () => { closeCalendar(); if (opts.onPick) opts.onPick(today); });
    pop.querySelector('[data-cal="cancel"]').addEventListener("click", closeCalendar);
  }
  render();
  openCalendar._outside = (e) => { if (!root.contains(e.target) && e.target !== anchor) closeCalendar(); };
  setTimeout(() => document.addEventListener("pointerdown", openCalendar._outside, true), 0);
}
function closeCalendar() {
  const root = $("#calendarRoot");
  if (root) root.innerHTML = "";
  if (openCalendar._outside) { document.removeEventListener("pointerdown", openCalendar._outside, true); openCalendar._outside = null; }
}
function attachCalendars(rootEl) {
  (rootEl || document).querySelectorAll("input[data-calendar]").forEach((input) => {
    input.addEventListener("click", () => {
      openCalendar(input, {
        value: input.value, min: input.dataset.min || "", max: input.dataset.max || "",
        onPick: (iso) => { input.value = iso; input.dispatchEvent(new Event("change", {bubbles: true})); },
      });
    });
  });
}

/* ---------- tab-bar dinamico del modulo ----------
   Declaras MODULE_TABS = [{id,label,icon,go?}...]; las secciones llevan
   data-tab-panel="<id>" y el control de escritorio, botones
   [data-tab-seg="<id>"]. En movil manda el tab-bar inferior; en
   escritorio, el segmentado. Ambos comparten setActiveTab(). */
let activeTabId = null, moduleTabsCfg = [], tabsOnTab = null;
function renderModuleTabbar() {
  if (window.ERP && ERP.setModuleTabs) ERP.setModuleTabs(moduleTabsCfg, activeTabId);
}
function setActiveTab(id) {
  activeTabId = id;
  $$("[data-tab-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.tabPanel !== id));
  $$("[data-tab-seg]").forEach((b) => b.classList.toggle("active", b.dataset.tabSeg === id));
  renderModuleTabbar();
  if (tabsOnTab) tabsOnTab(id);
}
function initModuleTabs(cfg) {
  moduleTabsCfg = cfg.tabs; tabsOnTab = cfg.onTab || null;
  $("#moduleTabbar").addEventListener("click", (e) => {
    const b = e.target.closest("[data-mtab]");
    if (!b) return;
    const t = moduleTabsCfg.find((x) => x.id === b.dataset.mtab);
    if (t && t.go) t.go(); else setActiveTab(b.dataset.mtab);
  });
  $$("[data-tab-seg]").forEach((b) => b.addEventListener("click", () => setActiveTab(b.dataset.tabSeg)));
  setActiveTab(cfg.tabs[0].id);
}


/* ---------- demo de la plantilla (borra al copiar) ---------- */
async function init() {
  try { await api("/erp/api/me"); }
  catch (e) { location.href = "/erp/"; return; }
  attachCalendars(document);
  initModuleTabs({
    tabs: [
      {id: "uno", label: "Uno", icon: "file"},
      {id: "dos", label: "Dos", icon: "list"},
    ],
    onTab: (id) => { /* cargar datos de la sección */ },
  });
  /* Atajos del Home (long-press): ?accion=<tab|accion-propia> */
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion && moduleTabsCfg.some((t) => t.id === accion)) setActiveTab(accion);
  const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
  on("#demoToast", () => toast("Guardado ✔"));
  on("#demoToastErr", () => toast("Algo salió mal", true));
  on("#demoToastUndo", () => toast("Elemento eliminado", {actionLabel: "Deshacer", onAction: () => toast("Restaurado")}));
  on("#demoSheet", () => openSheet("demoSheetEl"));
  on("#demoSheetClose", () => closeSheet("demoSheetEl"));
  on("#demoConfirm", async () => { if (await confirmDialog({title: "¿Eliminar?", message: "Esta acción no se puede deshacer.", danger: true, confirmText: "Eliminar"})) toast("Confirmado"); });
  on("#demoPrompt", async () => { const v = await promptDialog({title: "Nueva clave", label: "Clave temporal", password: true, required: false}); if (v !== null) toast("Valor: " + v); });
  on("#demoCalBtn", (e) => openCalendar(e.currentTarget, {value: $("#demoCal").value, onPick: (iso) => { $("#demoCal").value = iso; }}));
  on("#demoLoad", async () => { try { await api("/erp/api/modules"); } catch (e) { toast(e.message, true); } });
  $$("#demoList [data-demo-del]").forEach((b) => b.addEventListener("click", async () => {
    const item = b.closest(".item");
    await undoableDelete({
      title: "Eliminar elemento", message: "Demo: no se llama a ninguna API.", doneText: "Elemento eliminado (demo)",
      optimistic: () => item.remove(),
      restore: () => { $("#demoList").appendChild(item); },
      execute: async () => { /* en tu modulo: await api(BORRAR, …) */ },
    });
  }));
}
init();
