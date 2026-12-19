"use strict";
/* Módulo Proyectos (independiente): página propia en /modules/proyectos/,
   API en /api/modules/proyectos/*. Estilo visual heredado del kit ERP. */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

let me = null, currency = "RD$", company = "";
let currentView = "projects";
let projectsCache = [], currentProject = null, currentProjectPhases = [], currentProjectTasks = [];
let projectFilter = "active", projectSearch = "";
let taskFilterStatus = "", taskSearch = "";
let myTaskFilter = "active", myTaskSearch = "";
let editingProject = null, editingPhase = null, editingTask = null, editingMilestone = null;
let draggedTask = null, draggedPhaseId = null;
const pendingProjects = new Set(), pendingTasks = new Set(), pendingPhases = new Set(), pendingMilestones = new Set();

const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const STATUS_LABEL = { active: "Activo", on_hold: "En pausa", completed: "Completado", cancelled: "Cancelado" };
const PHASE_STATUS_LABEL = { pending: "Pendiente", in_progress: "En progreso", completed: "Completada" };
const TASK_STATUS_LABEL = { todo: "Por hacer", in_progress: "En progreso", review: "En revisión", done: "Hecho" };
const PRIORITY_LABEL = { low: "Baja", medium: "Media", high: "Alta", urgent: "Urgente" };
const PRIORITY_CLASS = { low: "priority-low", medium: "priority-medium", high: "priority-high", urgent: "priority-urgent" };

const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function fmtC(cents) { return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
function fmtN(n) { return (Number(n) || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
function todayISO() { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
function dmy(iso) { if (!iso) return ""; const p = String(iso).slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : String(iso); }
function daysAgo(iso) { if (!iso) return 0; return Math.max(0, Math.floor((Date.now() - new Date(String(iso).slice(0, 10) + "T12:00:00").getTime()) / 86400000)); }
function isOverdue(iso) { if (!iso) return false; return String(iso).slice(0, 10) < todayISO(); }

/* ---------- Carga / API ---------- */
let _apiInFlight = 0, _loaderTimer = null;
function loadingStart(quiet) { if (quiet) return; _apiInFlight++; const bar = $("#loadingBar"); if (bar) bar.classList.remove("hidden"); clearTimeout(_loaderTimer); _loaderTimer = setTimeout(() => { const p = $("#pageLoader"); if (p) p.classList.remove("hidden"); }, 350); }
function loadingEnd(quiet) { if (quiet) return; _apiInFlight = Math.max(0, _apiInFlight - 1); if (_apiInFlight > 0) return; clearTimeout(_loaderTimer); const bar = $("#loadingBar"); if (bar) bar.classList.add("hidden"); const p = $("#pageLoader"); if (p) p.classList.add("hidden"); }

async function api(path, opts) {
  opts = opts || {};
  loadingStart(opts.quiet);
  try {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: Object.assign({ "X-ERP-Request": "1" }, opts.body !== undefined ? { "Content-Type": "application/json" } : {}),
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "same-origin",
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* sin cuerpo */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("Error " + res.status));
      err.status = res.status; err.data = data;
      if (res.status === 401 && me && path !== "/erp/api/me") location.href = "/erp/";
      throw err;
    }
    return data;
  } finally {
    loadingEnd(opts.quiet);
  }
}

/* ---------- Toast / Dialog / Undo (kit) ---------- */
const ICONS = {
  folder: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
  "folder-plus": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><path d="M12 10v6M9 13h6"/>',
  "folder-open": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><path d="M6 19h12"/>',
  checklist: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  "check-square": '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  flag: '<path d="M13.5 22H18a2 2 0 0 0 2-2V4"/><path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v4"/><path d="M6 14h12"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  edit: '<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  arrowLeft: '<path d="M19 12H5"/><path d="M12 19l-7-7 7-7"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5M12 15V3"/>',
};
function icon(name) { return '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>"; }

function toast(msg, optsOrErr, onAction) {
  const isErr = optsOrErr === true;
  const opts = (optsOrErr && typeof optsOrErr === "object") ? optsOrErr : {};
  const action = opts.onAction || onAction || null;
  const t = $("#toast");
  t.innerHTML = '<span class="toast-msg">' + esc(msg) + "</span>" + (action ? '<button type="button" class="toast-undo">' + esc(opts.actionLabel || "Deshacer") + "</button>" : "") + (isErr ? "" : '<span class="toast-bar"></span>');
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toast._timer);
  const hide = () => t.classList.add("hidden");
  toast._timer = setTimeout(hide, opts.ms || 3200);
  if (action) {
    const btn = t.querySelector(".toast-undo");
    if (btn) btn.addEventListener("click", () => { clearTimeout(toast._timer); hide(); action(); });
  }
}

async function undoableDelete(opts) {
  opts = opts || {};
  const ok = await confirmDialog({ title: opts.title || "Eliminar", message: opts.message || "Esta acción se puede deshacer durante unos segundos.", confirmText: opts.confirmText || "Eliminar", cancelText: opts.cancelText || "Cancelar", danger: true });
  if (!ok) return false;
  let cancelled = false;
  if (opts.optimistic) opts.optimistic();
  toast(opts.doneText || "Eliminado", { actionLabel: opts.undoLabel || "Deshacer", ms: opts.undoWindowMs || 6000, onAction: () => { cancelled = true; if (opts.restore) opts.restore(); } });
  await new Promise((r) => setTimeout(r, opts.undoWindowMs || 6000));
  if (cancelled) return false;
  try { if (opts.execute) await opts.execute(); if (opts.onDone) opts.onDone(); return true; }
  catch (e) { if (opts.restore) opts.restore(); toast(e.message, true); return false; }
}

function _dialog(html, onMount) {
  const root = $("#dialogRoot");
  if (!root) return Promise.resolve(null);
  return new Promise((resolve) => {
    root.innerHTML = '<div class="dialog-backdrop"><div class="dialog" role="dialog" aria-modal="true">' + html + "</div></div>";
    const bd = root.firstElementChild;
    const close = (v) => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); resolve(v); };
    const onKey = (e) => { if (e.key === "Escape") close(null); };
    document.addEventListener("keydown", onKey);
    bd.addEventListener("click", (e) => { if (e.target === bd) close(null); });
    if (onMount) onMount(root.querySelector(".dialog"), close);
  });
}
function confirmDialog(opts) {
  opts = opts || {};
  return _dialog(
    "<h3>" + esc(opts.title || "Confirmar") + "</h3>" +
    (opts.message ? '<p class="dialog-msg">' + esc(opts.message) + "</p>" : "") +
    '<div class="dialog-actions">' +
    '<button type="button" class="btn-ghost" data-dlg="cancel">' + esc(opts.cancelText || "Cancelar") + "</button>" +
    '<button type="button" class="' + (opts.danger ? "btn-danger" : "btn-primary") + '" data-dlg="ok">' + esc(opts.confirmText || "Aceptar") + "</button></div>",
    (dlg, close) => {
      dlg.querySelector('[data-dlg="ok"]').addEventListener("click", () => close(true));
      dlg.querySelector('[data-dlg="cancel"]').addEventListener("click", () => close(false));
    });
}

/* ---------- Sheets ---------- */
function openSheet(id) {
  const bd = $("#" + id);
  if (!bd) return;
  bd.classList.remove("hidden");
  const sheet = bd.querySelector(".sheet");
  if (sheet) { sheet.style.transform = ""; sheet.style.transition = ""; }
  // Focus first input
  setTimeout(() => { const inp = bd.querySelector("input, select, textarea"); if (inp) inp.focus(); }, 100);
}
function closeSheet(id) {
  const bd = $("#" + id);
  if (!bd) return;
  bd.classList.add("hidden");
}
function setupSheetDrag(id) {
  const bd = $("#" + id);
  if (!bd) return;
  const sheet = bd.querySelector(".sheet");
  if (!sheet) return;
  const grip = bd.querySelector(".sheet-grip");
  const title = sheet.querySelector("h3");
  let startY = 0, currentY = 0, dragging = false;
  function onMove(e) { if (!dragging) return; currentY = (e.touches ? e.touches[0].clientY : e.clientY) - startY; if (currentY > 0) { sheet.style.transform = "translateY(" + currentY + "px)"; sheet.classList.add("dragging"); } }
  function onEnd() { if (!dragging) return; dragging = false; document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onEnd); document.removeEventListener("touchmove", onMove); document.removeEventListener("touchend", onEnd); sheet.style.transition = "transform .2s"; if (currentY > 100) { closeSheet(id); } else { sheet.style.transform = ""; } sheet.classList.remove("dragging"); currentY = 0; }
  function onStart(e) { if (e.target.closest("button, input, select, textarea, a")) return; dragging = true; startY = (e.touches ? e.touches[0].clientY : e.clientY) - currentY; sheet.style.transition = "none"; document.addEventListener("mousemove", onMove); document.addEventListener("mouseup", onEnd); document.addEventListener("touchmove", onMove, { passive: true }); document.addEventListener("touchend", onEnd); }
  if (grip) { grip.addEventListener("mousedown", onStart); grip.addEventListener("touchstart", onStart, { passive: true }); }
  if (title) { title.addEventListener("mousedown", onStart); title.addEventListener("touchstart", onStart, { passive: true }); }
  bd.querySelectorAll("[data-sheet-close]").forEach(btn => btn.addEventListener("click", () => closeSheet(id)));
  bd.addEventListener("click", (e) => { if (e.target === bd) closeSheet(id); });
}
function resetSheetForm(id) {
  const bd = $("#" + id);
  if (!bd) return;
  const form = bd.querySelector("form");
  if (form) form.reset();
  bd.querySelectorAll(".hidden").forEach(el => el.classList.add("hidden"));
  bd.querySelectorAll(".form-err").forEach(el => { el.textContent = ""; el.classList.add("hidden"); });
}

/* ---------- Inicialización ---------- */
document.addEventListener("DOMContentLoaded", async () => {
  // Cargar usuario
  const userData = await api("/erp/api/me", { quiet: true }).catch(() => null);
  if (!userData) { location.href = "/erp/"; return; }
  me = userData.user; currency = userData.currency || "RD$"; company = userData.company || "";
  $("#btnAvatar").textContent = (me.name || me.username || "?")[0].toUpperCase();

  // Inicializar sheets
  ["projectSheet", "phaseSheet", "taskSheet", "milestoneSheet", "timeEntrySheet", "editProjectSheet", "editPhaseSheet", "editMilestoneSheet"].forEach(setupSheetDrag);
  setupSheetDrag("aiChatSheet"); // por si acaso

  // Eventos globales
  $("#btnHome").addEventListener("click", (e) => { e.preventDefault(); location.href = "/erp/"; });
  $("#btnRefresh").addEventListener("click", () => refreshCurrentView());
  $("#fab").addEventListener("click", () => { if (currentView === "projects" || currentView === "project-detail") openProjectSheet(); else if (currentView === "my-tasks") openTaskSheet(); });
  $("#btnBackProjects").addEventListener("click", () => showView("projects"));
  $("#btnBackMyTasks").addEventListener("click", () => showView("projects"));

  // Tabs principales
  $$("#view-projects .seg button").forEach(btn => btn.addEventListener("click", () => { $$("#view-projects .seg button").forEach(b => b.classList.remove("active")); btn.classList.add("active"); projectFilter = btn.dataset.tabSeg; renderProjects(); }));
  $$("#view-project-detail .seg button").forEach(btn => btn.addEventListener("click", () => { $$("#view-project-detail .seg button").forEach(b => b.classList.remove("active")); btn.classList.add("active"); switchDetailTab(btn.dataset.tabSeg); }));

  // Module tabbar (mobile)
  $("#moduleTabbar").addEventListener("click", (e) => { const btn = e.target.closest(".nav-btn"); if (btn) { showView(btn.dataset.view); }});

  // Search
  $("#searchInput").addEventListener("input", debounce(() => { projectSearch = $("#searchInput").value.trim(); renderProjects(); }, 200));
  $("#taskSearchInput").addEventListener("input", debounce(() => { taskSearch = $("#taskSearchInput").value.trim(); renderTaskList(); }, 200));
  $("#taskFilterStatus").addEventListener("change", () => { taskFilterStatus = $("#taskFilterStatus").value; renderTaskList(); });
  $("#myTaskSearch").addEventListener("input", debounce(() => { myTaskSearch = $("#myTaskSearch").value.trim(); renderMyTasks(); }, 200));
  $("#myTaskFilter").addEventListener("change", () => { myTaskFilter = $("#myTaskFilter").value; renderMyTasks(); });

  // Forms
  $("#projectForm").addEventListener("submit", saveProject);
  $("#editProjectForm").addEventListener("submit", saveEditProject);
  $("#phaseForm").addEventListener("submit", savePhase);
  $("#editPhaseForm").addEventListener("submit", saveEditPhase);
  $("#taskForm").addEventListener("submit", saveTask);
  $("#milestoneForm").addEventListener("submit", saveMilestone);
  $("#editMilestoneForm").addEventListener("submit", saveEditMilestone);
  $("#timeEntryForm").addEventListener("submit", saveTimeEntry);

  // Botones cancel
  $$("[id^=btnCancel]").forEach(btn => btn.addEventListener("click", () => { const sheet = btn.closest(".sheet-backdrop"); if (sheet) closeSheet(sheet.id); }));

  // Botones delete
  $("#btnDeleteProject").addEventListener("click", () => deleteProject(editingProject));
  $("#btnDeleteTask").addEventListener("click", () => deleteTask(editingTask));

  // Botones nueva fase/tarea/hito/tiempo
  $("#btnNewPhase").addEventListener("click", () => openPhaseSheet());
  $("#btnNewTask").addEventListener("click", () => openTaskSheet());
  $("#btnNewMilestone").addEventListener("click", () => openMilestoneSheet());
  $("#btnNewTimeEntry").addEventListener("click", () => openTimeEntrySheet());
  $("#btnEditProject").addEventListener("click", () => openEditProjectSheet());

  // Parse URL para deep links
  const params = new URLSearchParams(location.search);
  if (params.get("accion") === "nuevo") openProjectSheet();
  else if (params.get("accion") === "tareas") showView("my-tasks");
  else if (params.get("accion") === "activos") { projectFilter = "active"; renderProjects(); }
  else if (params.get("proyecto")) { showProjectDetail(params.get("proyecto")); if (params.get("tarea")) setTimeout(() => openTaskSheet(params.get("tarea")), 300); }

  // Cargar lista inicial
  await loadProjects();
  showView("projects");
});

function debounce(fn, ms) { let t; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); }; }

/* ---------- Vistas ---------- */
function showView(view) {
  currentView = view;
  $$("#mainView > main > section").forEach(s => s.classList.add("hidden"));
  $$("#mainView .seg").forEach(s => s.classList.add("hidden"));
  $("#view-" + view.replace("_", "-")).classList.remove("hidden");
  if (view === "projects") { $("#view-projects .seg").classList.remove("hidden"); updateModuleTabbar("projects"); }
  else if (view === "project-detail") { $("#view-project-detail .seg").classList.remove("hidden"); updateModuleTabbar("project-detail"); }
  else if (view === "my-tasks") { updateModuleTabbar("my-tasks"); }
  // FAB
  const fab = $("#fab");
  if (view === "projects") { fab.textContent = "＋"; fab.setAttribute("aria-label", "Nuevo proyecto"); fab.classList.remove("report"); }
  else if (view === "project-detail") { fab.textContent = "＋"; fab.setAttribute("aria-label", "Nueva tarea"); fab.classList.add("report"); }
  else { fab.textContent = "＋"; fab.setAttribute("aria-label", "Nueva tarea"); fab.classList.add("report"); }
  window.scrollTo(0, 0);
}

function updateModuleTabbar(activeView) {
  const tabbar = $("#moduleTabbar");
  const items = [
    { view: "projects", label: "Proyectos", icon: "folder" },
    { view: "my-tasks", label: "Mis tareas", icon: "checklist" },
  ];
  tabbar.innerHTML = items.map(i => '<button type="button" class="nav-btn' + (i.view === activeView ? " active" : "") + '" data-view="' + i.view + '"><span class="nav-ico">' + icon(i.icon) + '</span><span>' + i.label + '</span></button>').join("");
  tabbar.classList.remove("hidden");
  // Close on outside click handled by setupSheetDrag
}

/* ---------- Proyectos: lista ---------- */
async function loadProjects() {
  try {
    const data = await api("/erp/api/modules/proyectos/projects?status=" + projectFilter);
    projectsCache = data.projects || [];
  } catch (e) { projectsCache = []; toast(e.message, true); }
  renderProjects();
}

function refreshCurrentView() {
  if (currentView === "projects") loadProjects();
  else if (currentView === "project-detail" && currentProject) loadProjectDetail(currentProject.id);
  else if (currentView === "my-tasks") loadMyTasks();
}

function renderProjects() {
  const list = $("#projectList"), listAll = $("#projectListAll"), listCompleted = $("#projectListCompleted");
  const empty = $("#projectEmpty"), emptyAll = $("#projectEmptyAll"), emptyCompleted = $("#projectEmptyCompleted");
  const skeleton = $("#moduleSkeleton");

  let filtered = projectsCache;
  if (projectSearch) {
    const q = projectSearch.toLowerCase();
    filtered = filtered.filter(p => p.name.toLowerCase().includes(q) || (p.description || "").toLowerCase().includes(q));
  }
  if (projectFilter !== "all") {
    filtered = filtered.filter(p => p.status === projectFilter);
  }

  [list, listAll, listCompleted].forEach(el => { if (el) el.innerHTML = ""; });
  [empty, emptyAll, emptyCompleted].forEach(el => { if (el) el.classList.add("hidden"); });
  if (skeleton) skeleton.classList.add("hidden");

  const renderFn = (p) => projectCardHTML(p);

  if (projectFilter === "active") {
    if (filtered.length === 0) { if (empty) empty.classList.remove("hidden"); }
    else { filtered.forEach(p => list.insertAdjacentHTML("beforeend", renderFn(p))); }
  } else if (projectFilter === "completed") {
    if (filtered.length === 0) { if (emptyCompleted) emptyCompleted.classList.remove("hidden"); }
    else { filtered.forEach(p => listCompleted.insertAdjacentHTML("beforeend", renderFn(p))); }
  } else {
    if (filtered.length === 0) { if (emptyAll) emptyAll.classList.remove("hidden"); }
    else { filtered.forEach(p => listAll.insertAdjacentHTML("beforeend", renderFn(p))); }
  }
  attachProjectCardEvents();
}

function projectCardHTML(p) {
  const progress = computeProjectProgress(p);
  return '<div class="project-card" data-id="' + esc(p.id) + '">' +
    '<div class="project-color" style="background:' + esc(p.color) + '"></div>' +
    '<div class="project-main">' +
    '<div class="project-name">' + esc(p.name) + '</div>' +
    '<div class="project-meta">' + (p.description ? esc(p.description).slice(0, 100) + (p.description.length > 100 ? "…" : "") : "Sin descripción") + '</div>' +
    '<div class="project-dates">' + (p.start_date ? "Inicio: " + dmy(p.start_date) : "") + (p.start_date && p.end_date ? " · " : "") + (p.end_date ? "Fin: " + dmy(p.end_date) : "") + '</div>' +
    '<div class="project-progress"><div class="progress-bar"><span style="width:' + progress + '%"></span></div><span class="project-status status-' + p.status + '">' + (STATUS_LABEL[p.status] || p.status) + '</span></div>' +
    '</div>' +
    '<div class="project-actions">' +
    '<button type="button" class="btn-ghost btn-sm btn-open-project" title="Abrir">Abrir</button>' +
    '<button type="button" class="btn-ghost btn-sm btn-edit-project" title="Editar">' + icon("edit") + '</button>' +
    '</div>' +
    '</div>';
}

function computeProjectProgress(p) {
  // Se calcula en el frontend basado en tareas cargadas; placeholder 0
  return 0;
}

function attachProjectCardEvents() {
  $$(".btn-open-project").forEach(btn => btn.addEventListener("click", (e) => { const card = e.target.closest(".project-card"); if (card) showProjectDetail(card.dataset.id); }));
  $$(".btn-edit-project").forEach(btn => btn.addEventListener("click", (e) => { const card = e.target.closest(".project-card"); if (card) openEditProjectSheet(card.dataset.id); }));
}

/* ---------- Detalle de proyecto ---------- */
async function showProjectDetail(pid) {
  currentProject = projectsCache.find(p => p.id === pid) || null;
  if (!currentProject) {
    try { const data = await api("/erp/api/modules/proyectos/projects/" + pid); currentProject = data.project; } catch (e) { toast(e.message, true); return; }
  }
  await loadProjectDetail(pid);
  showView("project-detail");
  $("#projName").textContent = currentProject.name;
  $("#projColorDot").style.background = currentProject.color;
  const metaParts = [];
  if (currentProject.start_date) metaParts.push("Inicio: " + dmy(currentProject.start_date));
  if (currentProject.end_date) metaParts.push("Fin: " + dmy(currentProject.end_date));
  metaParts.push("Estado: " + (STATUS_LABEL[currentProject.status] || currentProject.status));
  $("#projMeta").textContent = metaParts.join(" · ");
  // Switch to kanban tab by default
  switchDetailTab("kanban");
}

async function loadProjectDetail(pid) {
  try {
    const data = await api("/erp/api/modules/proyectos/projects/" + pid);
    currentProjectPhases = data.phases || [];
    currentProjectTasks = data.tasks || [];
    renderKanban();
    renderTaskList();
    renderMilestones(data.milestones || []);
    // renderTimeEntries if needed
  } catch (e) { toast(e.message, true); }
}

function switchDetailTab(tab) {
  $$("#view-project-detail [data-tab-panel]").forEach(p => p.classList.add("hidden"));
  $$("#view-project-detail .seg button").forEach(b => b.classList.remove("active"));
  const panel = $("#dtab-" + tab);
  const btn = $("#view-project-detail .seg button[data-tab-seg=" + tab + "]");
  if (panel) panel.classList.remove("hidden");
  if (btn) btn.classList.add("active");
  if (tab === "kanban") { $("#kanbanBoard").classList.remove("hidden"); $("#taskListView").classList.add("hidden"); renderKanban(); }
  else if (tab === "tasks") { $("#kanbanBoard").classList.add("hidden"); $("#taskListView").classList.remove("hidden"); renderTaskList(); }
  else if (tab === "milestones") renderMilestones();
  else if (tab === "time") renderTimeEntries();
}

/* ---------- Kanban ---------- */
function renderKanban() {
  const board = $("#kanbanBoard");
  if (!currentProjectPhases.length) {
    board.innerHTML = '<div class="empty" style="flex:1;text-align:center;padding:40px 20px"><p>No hay fases. Crea una para organizar tus tareas.</p><button type="button" class="btn-primary btn-sm" style="margin-top:10px" id="kanbanNewPhase">＋ Crear primera fase</button></div>';
    $("#kanbanNewPhase")?.addEventListener("click", openPhaseSheet);
    return;
  }
  board.innerHTML = currentProjectPhases.map(ph => kanbanColumnHTML(ph)).join("");
  attachKanbanEvents();
}

function kanbanColumnHTML(ph) {
  const tasksInPhase = currentProjectTasks.filter(t => t.phase_id === ph.id);
  const statusLabel = PHASE_STATUS_LABEL[ph.status] || ph.status;
  return '<div class="kanban-column" data-phase-id="' + esc(ph.id) + '">' +
    '<div class="kanban-column-header">' +
    '<span class="kanban-column-title">' + esc(ph.name) + '</span>' +
    '<span class="kanban-column-count">' + tasksInPhase.length + '</span>' +
    '</div>' +
    '<div class="kanban-tasks" data-phase-id="' + esc(ph.id) + '">' +
    tasksInPhase.map(t => kanbanTaskHTML(t)).join("") +
    '</div>' +
    '<div class="kanban-add-task" data-phase-id="' + esc(ph.id) + '">' + icon("plus") + ' Agregar tarea</div>' +
    '</div>';
}

function kanbanTaskHTML(t) {
  const overdue = isOverdue(t.due_date) && t.status !== "done";
  return '<div class="kanban-task' + (overdue ? " overdue" : "") + '" data-id="' + esc(t.id) + '" draggable="true">' +
    '<div class="kanban-task-title">' + esc(t.title) + '</div>' +
    '<div class="kanban-task-meta">' +
    '<span class="kanban-task-priority ' + PRIORITY_CLASS[t.priority] + '">' + PRIORITY_LABEL[t.priority] + '</span>' +
    (t.assignee_id ? '<span class="kanban-task-assignee">👤 ' + esc(t.assignee_id.slice(0, 8)) + '</span>' : "") +
    (t.due_date ? '<span class="kanban-task-due' + (overdue ? " overdue" : "") + '">' + icon("calendar") + ' ' + dmy(t.due_date) + '</span>' : "") +
    '</div>' +
    '</div>';
}

function attachKanbanEvents() {
  // Drag & drop tasks
  $$(".kanban-task").forEach(el => {
    el.addEventListener("dragstart", onDragStart);
    el.addEventListener("dragend", onDragEnd);
    el.addEventListener("click", (e) => { if (!draggedTask) openTaskSheet(el.dataset.id); });
  });
  $$(".kanban-tasks").forEach(el => {
    el.addEventListener("dragover", onDragOver);
    el.addEventListener("dragleave", onDragLeave);
    el.addEventListener("drop", onDrop);
  });
  $$(".kanban-add-task").forEach(el => {
    el.addEventListener("click", () => openTaskSheet(null, el.dataset.phaseId));
  });
}

function onDragStart(e) {
  draggedTask = e.target.closest(".kanban-task");
  if (!draggedTask) return;
  draggedTask.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", draggedTask.dataset.id);
}
function onDragEnd(e) {
  if (draggedTask) draggedTask.classList.remove("dragging");
  $$(".kanban-tasks").forEach(el => el.classList.remove("drag-over"));
  draggedTask = null;
}
function onDragOver(e) {
  e.preventDefault();
  const zone = e.target.closest(".kanban-tasks");
  if (zone) zone.classList.add("drag-over");
}
function onDragLeave(e) {
  const zone = e.target.closest(".kanban-tasks");
  if (zone && !zone.contains(e.relatedTarget)) zone.classList.remove("drag-over");
}
async function onDrop(e) {
  e.preventDefault();
  const zone = e.target.closest(".kanban-tasks");
  if (!zone || !draggedTask) return;
  zone.classList.remove("drag-over");
  const newPhaseId = zone.dataset.phaseId;
  const taskId = draggedTask.dataset.id;
  if (draggedTask.parentElement.dataset.phaseId === newPhaseId) return; // same phase
  try {
    await api("/erp/api/modules/proyectos/tasks/" + taskId, { method: "PATCH", body: { phase_id: newPhaseId } });
    toast("Tarea movida a " + (currentProjectPhases.find(p => p.id === newPhaseId) || {}).name);
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

/* ---------- Task List ---------- */
function renderTaskList() {
  const list = $("#taskList"), empty = $("#taskEmpty");
  let tasks = currentProjectTasks;
  if (taskSearch) { const q = taskSearch.toLowerCase(); tasks = tasks.filter(t => t.title.toLowerCase().includes(q) || (t.description || "").toLowerCase().includes(q)); }
  if (taskFilterStatus) tasks = tasks.filter(t => t.status === taskFilterStatus);
  if (tasks.length === 0) { list.innerHTML = ""; empty.classList.remove("hidden"); return; }
  empty.classList.add("hidden");
  list.innerHTML = tasks.map(t => taskItemHTML(t)).join("");
  $$("#taskList .task-item").forEach(el => el.addEventListener("click", () => openTaskSheet(el.dataset.id)));
}

function taskItemHTML(t) {
  const overdue = isOverdue(t.due_date) && t.status !== "done";
  return '<div class="task-item" data-id="' + esc(t.id) + '">' +
    '<div class="task-main">' +
    '<div class="task-title">' + esc(t.title) + '</div>' +
    '<div class="task-meta">' +
    (t.phase_id ? '<span class="task-phase">' + esc((currentProjectPhases.find(p => p.id === t.phase_id) || {}).name || t.phase_id) + '</span>' : "") +
    '<span class="task-priority ' + PRIORITY_CLASS[t.priority] + '">' + PRIORITY_LABEL[t.priority] + '</span>' +
    (t.due_date ? '<span class="task-due' + (overdue ? " overdue" : "") + '">' + icon("calendar") + ' ' + dmy(t.due_date) + '</span>' : "") +
    '</div>' +
    '</div>' +
    '<div class="task-side">' +
    (t.assignee_id ? '<div class="task-assignee">👤 ' + esc(t.assignee_id.slice(0, 8)) + '</div>' : "") +
    (t.estimated_hours ? '<div class="task-hours">' + icon("clock") + ' ' + t.estimated_hours + 'h est.</div>' : "") +
    '<span class="badge badge-' + t.status + '">' + (TASK_STATUS_LABEL[t.status] || t.status) + '</span>' +
    '</div>' +
    '</div>';
}

/* ---------- Milestones ---------- */
function renderMilestones(milestones) {
  const list = $("#milestoneList"), empty = $("#milestoneEmpty");
  const data = milestones || (currentProject ? (currentProject.milestones || []) : []);
  if (!data.length) { list.innerHTML = ""; empty.classList.remove("hidden"); return; }
  empty.classList.add("hidden");
  list.innerHTML = data.map(ms => milestoneItemHTML(ms)).join("");
  attachMilestoneEvents();
}

function milestoneItemHTML(ms) {
  const completed = !!ms.completed_at;
  const overdue = !completed && isOverdue(ms.due_date);
  return '<div class="milestone-item' + (completed ? " completed" : "") + '" data-id="' + esc(ms.id) + '">' +
    '<div class="milestone-dot" style="background:' + (completed ? "var(--green)" : (overdue ? "var(--red)" : "var(--brand)")) + '"></div>' +
    '<div class="milestone-main">' +
    '<div class="milestone-name">' + esc(ms.name) + '</div>' +
    (ms.description ? '<div class="milestone-desc">' + esc(ms.description) + '</div>' : "") +
    '<div class="milestone-date' + (overdue ? " overdue" : "") + '">' + icon("flag") + ' ' + dmy(ms.due_date) + (completed ? ' · Completado: ' + dmy(ms.completed_at) : "") + '</div>' +
    '</div>' +
    '<div class="milestone-actions">' +
    '<button type="button" class="btn-ghost btn-sm btn-edit-ms" title="Editar">' + icon("edit") + '</button>' +
    '<button type="button" class="btn-danger btn-sm btn-del-ms" title="Eliminar">' + icon("trash") + '</button>' +
    '</div>' +
    '</div>';
}

function attachMilestoneEvents() {
  $$(".btn-edit-ms").forEach(btn => btn.addEventListener("click", (e) => { const item = e.target.closest(".milestone-item"); if (item) openEditMilestoneSheet(item.dataset.id); }));
  $$(".btn-del-ms").forEach(btn => btn.addEventListener("click", (e) => { const item = e.target.closest(".milestone-item"); if (item) deleteMilestone(item.dataset.id); }));
}

/* ---------- Time Entries ---------- */
function renderTimeEntries() {
  // Para simplificar, cargamos todas las tareas y sus time entries
  // En una versión completa se haría una llamada dedicada
  const list = $("#timeEntryList"), empty = $("#timeEmpty");
  if (!currentProjectTasks.length) { list.innerHTML = ""; empty.classList.remove("hidden"); empty.querySelector("p").textContent = "No hay tareas para registrar tiempo."; return; }
  // Placeholder: mostrar link para registrar
  list.innerHTML = '<div class="empty"><p>Selecciona una tarea en el Kanban o Lista y usa "Registrar horas".</p></div>';
  empty.classList.add("hidden");
}

/* ---------- My Tasks ---------- */
async function loadMyTasks() {
  if (!me) return;
  try {
    const data = await api("/erp/api/modules/proyectos/projects?status=active"); // reusamos para obtener proyectos
    // En una API real habría endpoint /my-tasks; simulamos filtrando
    const allTasks = [];
    for (const p of data.projects || []) {
      const td = await api("/erp/api/modules/proyectos/projects/" + p.id + "/tasks?mine=1", { quiet: true }).catch(() => ({ tasks: [] }));
      allTasks.push(...(td.tasks || []).map(t => ({ ...t, project_name: p.name, project_color: p.color })));
    }
    renderMyTasksList(allTasks);
  } catch (e) { toast(e.message, true); }
}

function renderMyTasksList(tasks) {
  const list = $("#myTaskList"), empty = $("#myTaskEmpty");
  let filtered = tasks;
  if (myTaskSearch) { const q = myTaskSearch.toLowerCase(); filtered = filtered.filter(t => t.title.toLowerCase().includes(q) || (t.description || "").toLowerCase().includes(q)); }
  if (myTaskFilter === "active") filtered = filtered.filter(t => ["todo", "in_progress", "review"].includes(t.status));
  else if (myTaskFilter === "overdue") filtered = filtered.filter(t => isOverdue(t.due_date) && t.status !== "done");
  else if (myTaskFilter !== "all") filtered = filtered.filter(t => t.status === myTaskFilter);
  if (filtered.length === 0) { list.innerHTML = ""; empty.classList.remove("hidden"); return; }
  empty.classList.add("hidden");
  list.innerHTML = filtered.map(t => myTaskItemHTML(t)).join("");
  $$("#myTaskList .my-task-item").forEach(el => el.addEventListener("click", () => { showProjectDetail(t.project_id); setTimeout(() => openTaskSheet(t.id), 300); }));
}

function myTaskItemHTML(t) {
  const overdue = isOverdue(t.due_date) && t.status !== "done";
  return '<div class="my-task-item" data-id="' + esc(t.id) + '" data-project="' + esc(t.project_id) + '">' +
    '<div class="my-task-main">' +
    '<div class="my-task-title">' + esc(t.title) + '</div>' +
    '<div class="my-task-project" style="color:' + esc(t.project_color) + '">' + esc(t.project_name) + '</div>' +
    '<div class="my-task-meta">' +
    '<span class="task-priority ' + PRIORITY_CLASS[t.priority] + '">' + PRIORITY_LABEL[t.priority] + '</span>' +
    '<span class="badge badge-' + t.status + '">' + (TASK_STATUS_LABEL[t.status] || t.status) + '</span>' +
    (t.due_date ? '<span class="my-task-due' + (overdue ? " overdue" : "") + '">' + icon("calendar") + ' ' + dmy(t.due_date) + '</span>' : "") +
    '</div>' +
    '</div>' +
    '</div>';
}

/* ---------- Sheets: Project ---------- */
function openProjectSheet() {
  editingProject = null;
  resetSheetForm("projectSheet");
  $("#projectSheetTitle").textContent = "Nuevo proyecto";
  $("#btnDeleteProject").classList.add("hidden");
  $("#prjStart").value = todayISO();
  openSheet("projectSheet");
}

function openEditProjectSheet(pid) {
  const p = projectsCache.find(x => x.id === pid) || currentProject;
  if (!p) return;
  editingProject = p.id;
  $("#projectSheetTitle").textContent = "Editar proyecto";
  $("#prjName").value = p.name;
  $("#prjDesc").value = p.description || "";
  $("#prjStart").value = p.start_date || "";
  $("#prjEnd").value = p.end_date || "";
  $("#prjColor").value = p.color || "#0f766e";
  $("#btnDeleteProject").classList.remove("hidden");
  openSheet("projectSheet");
}

async function saveProject(e) {
  e.preventDefault();
  const name = $("#prjName").value.trim();
  if (!name) return;
  const payload = {
    name, description: $("#prjDesc").value.trim(),
    start_date: $("#prjStart").value, end_date: $("#prjEnd").value,
    color: $("#prjColor").value,
  };
  try {
    if (editingProject) {
      await api("/erp/api/modules/proyectos/projects/" + editingProject, { method: "PATCH", body: payload });
      toast("Proyecto actualizado");
    } else {
      const data = await api("/erp/api/modules/proyectos/projects", { method: "POST", body: payload });
      toast("Proyecto creado");
    }
    closeSheet("projectSheet");
    await loadProjects();
  } catch (err) { toast(err.message, true); }
}

async function deleteProject(pid) {
  if (!pid) return;
  const ok = await confirmDialog({ title: "Eliminar proyecto", message: "Se eliminarán todas sus fases, tareas, hitos y registros de tiempo. ¿Continuar?", danger: true });
  if (!ok) return;
  try {
    await api("/erp/api/modules/proyectos/projects/" + pid, { method: "DELETE" });
    closeSheet("projectSheet");
    toast("Proyecto eliminado");
    await loadProjects();
    if (currentProject && currentProject.id === pid) showView("projects");
  } catch (err) { toast(err.message, true); }
}

/* ---------- Sheets: Phase ---------- */
function openPhaseSheet(phaseId) {
  editingPhase = phaseId || null;
  resetSheetForm("phaseSheet");
  if (phaseId) {
    const ph = currentProjectPhases.find(x => x.id === phaseId);
    if (ph) {
      $("#phName").value = ph.name;
      $("#phDesc").value = ph.description || "";
      $("#phStart").value = ph.start_date || "";
      $("#phEnd").value = ph.end_date || "";
      document.querySelector("#phaseSheet h3").textContent = "Editar fase";
    }
  } else {
    document.querySelector("#phaseSheet h3").textContent = "Nueva fase";
  }
  openSheet("phaseSheet");
}

async function savePhase(e) {
  e.preventDefault();
  const name = $("#phName").value.trim();
  if (!name) return;
  const payload = { name, description: $("#phDesc").value.trim(), start_date: $("#phStart").value, end_date: $("#phEnd").value };
  try {
    if (editingPhase) {
      await api("/erp/api/modules/proyectos/phases/" + editingPhase, { method: "PATCH", body: payload });
      toast("Fase actualizada");
    } else {
      await api("/erp/api/modules/proyectos/projects/" + currentProject.id + "/phases", { method: "POST", body: payload });
      toast("Fase creada");
    }
    closeSheet("phaseSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

async function saveEditPhase(e) {
  e.preventDefault();
  if (!editingPhase) return;
  const payload = { name: $("#ephName").value.trim(), description: $("#ephDesc").value.trim(), start_date: $("#ephStart").value, end_date: $("#ephEnd").value, status: $("#ephStatus").value };
  try {
    await api("/erp/api/modules/proyectos/phases/" + editingPhase, { method: "PATCH", body: payload });
    toast("Fase actualizada");
    closeSheet("editPhaseSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

/* ---------- Sheets: Task ---------- */
function openTaskSheet(taskId, phaseId) {
  editingTask = taskId || null;
  resetSheetForm("taskSheet");
  // Cargar fases para el select
  const phaseSelect = $("#tskPhase");
  phaseSelect.innerHTML = '<option value="">— Sin fase —</option>' + currentProjectPhases.map(p => '<option value="' + esc(p.id) + '">' + esc(p.name) + '</option>').join("");
  if (phaseId) phaseSelect.value = phaseId;
  // Cargar usuarios (simplificado: solo yo por ahora)
  const assigneeSelect = $("#tskAssignee");
  assigneeSelect.innerHTML = '<option value="">— Sin asignar —</option><option value="' + esc(me.id) + '">' + esc(me.name || me.username) + ' (yo)</option>';
  if (taskId) {
    const t = currentProjectTasks.find(x => x.id === taskId);
    if (t) {
      $("#tskTitle").value = t.title;
      $("#tskDesc").value = t.description || "";
      $("#tskPhase").value = t.phase_id || "";
      $("#tskPriority").value = t.priority;
      $("#tskAssignee").value = t.assignee_id || "";
      $("#tskDue").value = t.due_date || "";
      $("#tskEstHours").value = t.estimated_hours || "";
      document.querySelector("#taskSheet h3").textContent = "Editar tarea";
      $("#btnDeleteTask").classList.remove("hidden");
    }
  } else {
    document.querySelector("#taskSheet h3").textContent = "Nueva tarea";
    $("#btnDeleteTask").classList.add("hidden");
    $("#tskDue").value = todayISO();
  }
  openSheet("taskSheet");
}

async function saveTask(e) {
  e.preventDefault();
  const title = $("#tskTitle").value.trim();
  if (!title) return;
  const payload = {
    title, description: $("#tskDesc").value.trim(),
    phase_id: $("#tskPhase").value || null,
    priority: $("#tskPriority").value,
    assignee_id: $("#tskAssignee").value || "",
    due_date: $("#tskDue").value,
    estimated_hours: parseFloat($("#tskEstHours").value) || 0,
  };
  try {
    if (editingTask) {
      await api("/erp/api/modules/proyectos/tasks/" + editingTask, { method: "PATCH", body: payload });
      toast("Tarea actualizada");
    } else {
      await api("/erp/api/modules/proyectos/projects/" + currentProject.id + "/tasks", { method: "POST", body: payload });
      toast("Tarea creada");
    }
    closeSheet("taskSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

async function deleteTask(tid) {
  if (!tid) return;
  const ok = await confirmDialog({ title: "Eliminar tarea", message: "También se borrarán sus registros de tiempo. ¿Continuar?", danger: true });
  if (!ok) return;
  try {
    await api("/erp/api/modules/proyectos/tasks/" + tid, { method: "DELETE" });
    closeSheet("taskSheet");
    toast("Tarea eliminada");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

/* ---------- Sheets: Milestone ---------- */
function openMilestoneSheet() {
  editingMilestone = null;
  resetSheetForm("milestoneSheet");
  $("#msDue").value = todayISO();
  openSheet("milestoneSheet");
}

function openEditMilestoneSheet(msId) {
  const ms = (currentProject.milestones || []).find(x => x.id === msId);
  if (!ms) return;
  editingMilestone = msId;
  $("#emsName").value = ms.name;
  $("#emsDesc").value = ms.description || "";
  $("#emsDue").value = ms.due_date;
  $("#emsCompleted").value = ms.completed_at ? "now" : "";
  openSheet("editMilestoneSheet");
}

async function saveMilestone(e) {
  e.preventDefault();
  const name = $("#msName").value.trim();
  const due = $("#msDue").value;
  if (!name || !due) return;
  try {
    await api("/erp/api/modules/proyectos/projects/" + currentProject.id + "/milestones", { method: "POST", body: { name, description: $("#msDesc").value.trim(), due_date: due } });
    toast("Hito creado");
    closeSheet("milestoneSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

async function saveEditMilestone(e) {
  e.preventDefault();
  if (!editingMilestone) return;
  const payload = { name: $("#emsName").value.trim(), description: $("#emsDesc").value.trim(), due_date: $("#emsDue").value };
  if ($("#emsCompleted").value === "now") payload.completed_at = todayISO();
  try {
    await api("/erp/api/modules/proyectos/milestones/" + editingMilestone, { method: "PATCH", body: payload });
    toast("Hito actualizado");
    closeSheet("editMilestoneSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

async function deleteMilestone(msId) {
  const ok = await confirmDialog({ title: "Eliminar hito", danger: true });
  if (!ok) return;
  try {
    await api("/erp/api/modules/proyectos/milestones/" + msId, { method: "DELETE" });
    toast("Hito eliminado");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}

/* ---------- Sheets: Time Entry ---------- */
function openTimeEntrySheet(taskId) {
  resetSheetForm("timeEntrySheet");
  const taskSelect = $("#teTask");
  taskSelect.innerHTML = '<option value="">Selecciona una tarea</option>' + currentProjectTasks.map(t => '<option value="' + esc(t.id) + '">' + esc(t.title) + '</option>').join("");
  if (taskId) taskSelect.value = taskId;
  $("#teDate").value = todayISO();
  openSheet("timeEntrySheet");
}

async function saveTimeEntry(e) {
  e.preventDefault();
  const taskId = $("#teTask").value;
  const date = $("#teDate").value;
  const hours = parseFloat($("#teHours").value);
  if (!taskId || !date || !hours) return;
  try {
    await api("/erp/api/modules/proyectos/tasks/" + taskId + "/time", { method: "POST", body: { date, hours, description: $("#teDesc").value.trim() } });
    toast("Horas registradas");
    closeSheet("timeEntrySheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { toast(err.message, true); }
}