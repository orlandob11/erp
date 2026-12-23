"use strict";
if (window.ERP) ERP.chatSuggests = [["Resumen de proyectos", "Dame un resumen de mis proyectos por estado y mis tareas pendientes"], ["Mis tareas", "¿Qué tareas tengo asignadas y cuáles están vencidas?"], ["Nuevo proyecto", "Ayúdame a crear un proyecto nuevo"]];
/* Módulo Proyectos (independiente): página propia en /modules/proyectos/,
   API en /api/modules/proyectos/*. Estilo visual heredado del kit ERP. */

let me = null, currency = "RD$", company = "";
let currentView = "projects";
let currentDetailTab = "kanban";
let projectsCache = [], currentProject = null, currentProjectPhases = [], currentProjectTasks = [], currentProjectMilestones = [];
let myTasksCache = [];
let usersCache = {}; // id -> nombre (best-effort: /api/users es solo-admin)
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

function fmtC(cents) { return currency + " " + (Number(cents || 0) / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
function fmtN(n) { return (Number(n) || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
function assigneeLabel(id) {
  if (!id) return "";
  if (me && id === me.id) return (me.name || me.username || "Yo") + " (yo)";
  return usersCache[id] || "Usuario";
}
function assigneeInitials(id) {
  const label = assigneeLabel(id).replace(/\s*\(yo\)\s*$/, "");
  return label.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join("") || "?";
}
async function loadUsersMap() {
  try {
    const d = await api("/erp/api/users", { quiet: true });
    (d.users || []).forEach(u => { usersCache[u.id] = u.name || u.username || ""; });
  } catch (e) { /* no-admin: sin nombres de otros usuarios */ }
}
function daysAgo(iso) { if (!iso) return 0; return Math.max(0, Math.floor((Date.now() - new Date(String(iso).slice(0, 10) + "T12:00:00").getTime()) / 86400000)); }
function isOverdue(iso) { if (!iso) return false; return String(iso).slice(0, 10) < todayISO(); }

/* ---------- Carga / API ---------- */


/* ---------- Toast / Dialog / Undo (kit) ---------- */





/* ---------- Sheets ---------- */
function resetSheetForm(id) {
  const bd = $("#" + id);
  if (!bd) return;
  const form = bd.querySelector("form");
  if (form) form.reset();
  bd.querySelectorAll(".form-err").forEach(el => { el.textContent = ""; el.classList.add("hidden"); });
}

/* ---------- Inicialización ---------- */
async function initProyectos() {
  if (initProyectos._started) return;
  initProyectos._started = true;
  // Cargar usuario
  const userData = await api("/erp/api/me", { quiet: true }).catch(() => null);
  if (!userData) { location.href = "/erp/"; return; }
  me = userData.user; currency = userData.currency || "RD$"; company = userData.company || "";
  $("#btnAvatar").textContent = (me.name || me.username || "?")[0].toUpperCase();
  loadUsersMap();

  // Inicializar sheets (canonico: descubre todos los .sheet-backdrop, incluido el chat IA)

  // Eventos globales
  $("#btnHome").addEventListener("click", (e) => { e.preventDefault(); location.href = "/erp/"; });
  $("#btnRefresh").addEventListener("click", () => refreshCurrentView());
  // El FAB lo maneja ERP.setFab desde showView (core).
  $("#btnBackProjects").addEventListener("click", () => showView("projects"));
  $("#btnBackMyTasks").addEventListener("click", () => showView("projects"));

  // Tabs principales
  $$("#view-projects .seg button").forEach(btn => btn.addEventListener("click", () => { $$("#view-projects .seg button").forEach(b => b.classList.remove("active")); btn.classList.add("active"); projectFilter = btn.dataset.tabSeg; loadProjects(); }));
  $$("#view-project-detail .seg button").forEach(btn => btn.addEventListener("click", () => { $$("#view-project-detail .seg button").forEach(b => b.classList.remove("active")); btn.classList.add("active"); switchDetailTab(btn.dataset.tabSeg); }));

  // Module tabbar (mobile)
  // El click del tab-bar lo delega app/tabbar.js (via onModuleTab en updateModuleTabbar).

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
  $("#btnDeleteProjectEdit").addEventListener("click", () => deleteProject(editingProject));
  $("#btnDeleteTask").addEventListener("click", () => deleteTask(editingTask));
  $("#btnDeletePhaseEdit").addEventListener("click", () => deletePhase(editingPhase));

  // Botón nuevo proyecto (escritorio)
  $("#btnNewProject").addEventListener("click", () => openProjectSheet());
  $("#btnMyTasks").addEventListener("click", () => showView("my-tasks"));

  // Botones nueva fase/tarea/hito/tiempo
  $("#btnNewPhase").addEventListener("click", () => openPhaseSheet());
  $("#btnNewTask").addEventListener("click", () => openTaskSheet());
  $("#btnNewMilestone").addEventListener("click", () => openMilestoneSheet());
  $("#btnNewTimeEntry").addEventListener("click", () => openTimeEntrySheet());
  $("#btnEditProject").addEventListener("click", () => openEditProjectSheet(currentProject && currentProject.id));

  // Parse URL para deep links
  const params = new URLSearchParams(location.search);
  let startView = "projects";
  if (params.get("accion") === "nuevo") openProjectSheet();
  else if (params.get("accion") === "tareas") { startView = "my-tasks"; showView("my-tasks"); }
  else if (params.get("accion") === "activos") { projectFilter = "active"; renderProjects(); }
  else if (params.get("proyecto")) { startView = "project-detail"; showProjectDetail(params.get("proyecto")); if (params.get("tarea")) setTimeout(() => openTaskSheet(params.get("tarea")), 300); }

  // Cargar lista inicial
  await loadProjects();
  showView(startView);
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initProyectos);
else initProyectos();
window.__erpMount = initProyectos;


/* ---------- Vistas ---------- */
function showView(view) {
  currentView = view;
  $$("#mainView > main > section").forEach(s => s.classList.add("hidden"));
  $$("#mainView .seg").forEach(s => s.classList.add("hidden"));
  $("#view-" + view.replace("_", "-")).classList.remove("hidden");
  if (view === "projects") { $("#view-projects .seg").classList.remove("hidden"); updateModuleTabbar("projects"); }
  else if (view === "project-detail") { $("#view-project-detail .seg").classList.remove("hidden"); updateModuleTabbar("project-detail"); }
  else if (view === "my-tasks") { updateModuleTabbar("my-tasks"); loadMyTasks(); }
  // FAB (mecanismo del core; este modulo solo declara etiqueta/accion)
  if (window.ERP && ERP.setFab) {
    if (view === "projects") ERP.setFab({label: "Nuevo proyecto", action: () => openProjectSheet(), report: false});
    else ERP.setFab({label: "Nueva tarea", action: () => openTaskSheet(), report: true});
  }
  window.scrollTo(0, 0);
}

/* Tab-bar dinamico del modulo (mismo patron que initModuleTabs de _template/gastos):
   en lista/mis-tareas cambia de vista; en el detalle cambia de tab (kanban/lista/hitos/tiempo). */
function onModuleTab(t) {
  if (t.detail) switchDetailTab(t.detail);
  else if (t.view) showView(t.view);
}
function updateModuleTabbar(activeView) {
  if (!window.ERP || !ERP.setModuleTabs) return;
  if (activeView === "project-detail") {
    ERP.setModuleTabs([
      { id: "projects", view: "projects", label: "Proyectos", icon: "folder" },
      { id: "kanban", detail: "kanban", label: "Kanban", icon: "kanban" },
      { id: "tasks", detail: "tasks", label: "Lista", icon: "checklist" },
      { id: "milestones", detail: "milestones", label: "Hitos", icon: "flag" },
      { id: "time", detail: "time", label: "Tiempo", icon: "clock" },
    ], currentDetailTab, onModuleTab);
  } else {
    ERP.setModuleTabs([
      { id: "projects", view: "projects", label: "Proyectos", icon: "folder" },
      { id: "my-tasks", view: "my-tasks", label: "Mis tareas", icon: "checklist" },
    ], activeView, onModuleTab);
  }
}

/* ---------- Proyectos: lista ---------- */
async function loadProjects() {
  try {
    const data = await api("/erp/api/modules/proyectos/projects?status=" + projectFilter);
    projectsCache = data.projects || [];
  } catch (e) { projectsCache = []; toast(e.message, true); }
  renderProjects();
  await loadSummary();
}

async function loadSummary() {
  const box = $("#summaryCards");
  if (!box) return;
  try {
    const d = await api("/erp/api/modules/proyectos/dashboard", { quiet: true });
    const byStatus = d.projects_by_status || {};
    const mine = d.my_tasks_by_status || {};
    const pending = (mine.todo || 0) + (mine.in_progress || 0) + (mine.review || 0);
    const cards = [
      ["Proyectos activos", byStatus.active || 0, ""],
      ["Mis tareas pendientes", pending, ""],
      ["Tareas vencidas", d.overdue_count || 0, d.overdue_count ? "warn" : ""],
      ["Horas esta semana", fmtN(d.hours_this_week || 0) + " h", "ok"],
    ];
    box.innerHTML = cards.map(c => '<div class="card sum-card' + (c[2] ? " " + c[2] : "") + '"><span class="sum-label">' + esc(c[0]) + '</span><span class="sum-amount">' + esc(c[1]) + '</span></div>').join("");
  } catch (e) { box.innerHTML = ""; }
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
  [["active", "#gtab-active"], ["all", "#gtab-all"], ["completed", "#gtab-completed"]].forEach(([f, sel]) => { const p = $(sel); if (p) p.classList.toggle("hidden", projectFilter !== f); });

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
  const total = p.tasks_total || 0, done = p.tasks_done || 0;
  const progressText = total ? (progress + "% · " + done + "/" + total + " tareas") : "Sin tareas";
  const dateParts = [];
  if (p.start_date) dateParts.push("Inicio: " + dmy(p.start_date));
  if (p.end_date) dateParts.push("Fin: " + dmy(p.end_date));
  const endOverdue = p.end_date && isOverdue(p.end_date) && (p.status === "active" || p.status === "on_hold");
  return '<div class="item project-card" data-id="' + esc(p.id) + '">' +
    '<div class="project-color" style="background:' + esc(p.color) + '"></div>' +
    '<div class="item-main project-main">' +
    '<div class="item-title project-name" title="' + esc(p.name) + '">' + esc(p.name) + '</div>' +
    '<div class="item-meta project-meta">' + (p.description ? esc(p.description).slice(0, 100) + (p.description.length > 100 ? "…" : "") : "Sin descripción") + '</div>' +
    (dateParts.length ? '<div class="project-dates' + (endOverdue ? ' overdue' : '') + '">' + icon("calendar") + ' ' + esc(dateParts.join(" · ")) + (endOverdue ? " · Vencido" : "") + '</div>' : "") +
    '<div class="project-progress"><div class="progress-bar"><span style="width:' + progress + '%"></span></div><span class="project-progress-pct">' + esc(progressText) + '</span><span class="project-status status-' + p.status + '">' + (STATUS_LABEL[p.status] || p.status) + '</span></div>' +
    '</div>' +
    '<div class="item-side project-actions">' +
    '<button type="button" class="btn-primary btn-sm btn-open-project" title="Abrir">Abrir</button>' +
    '<button type="button" class="btn-ghost btn-sm btn-edit-project" title="Editar" aria-label="Editar proyecto">' + icon("edit") + '</button>' +
    '</div>' +
    '</div>';
}

function computeProjectProgress(p) {
  if (typeof p.progress === "number") return Math.max(0, Math.min(100, p.progress));
  const total = p.tasks_total || 0;
  return total ? Math.round((p.tasks_done || 0) * 100 / total) : 0;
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
    currentProjectMilestones = data.milestones || [];
    renderKanban();
    renderTaskList();
    renderMilestones(data.milestones || []);
    // renderTimeEntries if needed
  } catch (e) { toast(e.message, true); }
}

function switchDetailTab(tab) {
  currentDetailTab = tab;
  updateModuleTabbar("project-detail");
  $$("#view-project-detail [data-tab-panel]").forEach(p => p.classList.add("hidden"));
  $$("#view-project-detail .seg button").forEach(b => b.classList.remove("active"));
  const panel = $("#dtab-" + tab);
  const btn = $("#view-project-detail .seg button[data-tab-seg=" + tab + "]");
  if (panel) panel.classList.remove("hidden");
  if (btn) btn.classList.add("active");
  if (tab === "kanban") { $("#kanbanBoard").classList.remove("hidden"); $("#taskListView").classList.add("hidden"); renderKanban(); }
  else if (tab === "tasks") { $("#kanbanBoard").classList.add("hidden"); $("#taskListView").classList.remove("hidden"); renderTaskList(); }
  else if (tab === "milestones") { $("#kanbanBoard").classList.add("hidden"); $("#taskListView").classList.add("hidden"); renderMilestones(); }
  else if (tab === "time") { $("#kanbanBoard").classList.add("hidden"); $("#taskListView").classList.add("hidden"); renderTimeEntries(); }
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
    '<button type="button" class="btn-ghost btn-sm btn-edit-phase" data-phase-id="' + esc(ph.id) + '" title="Editar fase" aria-label="Editar fase">' + icon("edit") + '</button>' +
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
    (t.assignee_id ? '<span class="kanban-task-assignee"><span class="task-avatar">' + esc(assigneeInitials(t.assignee_id)) + '</span>' + esc(assigneeLabel(t.assignee_id)) + '</span>' : "") +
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
  $$(".btn-edit-phase").forEach(el => {
    el.addEventListener("click", (e) => { e.stopPropagation(); openEditPhaseSheet(el.dataset.phaseId); });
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
  const est = Number(t.estimated_hours) || 0, act = Number(t.actual_hours) || 0;
  const hoursText = est && act ? (fmtN(act) + "/" + fmtN(est) + " h") : est ? (fmtN(est) + " h est.") : act ? (fmtN(act) + " h") : "";
  return '<div class="item task-item" data-id="' + esc(t.id) + '">' +
    '<div class="task-bar bar-' + esc(t.status) + '"></div>' +
    '<div class="item-main task-main">' +
    '<div class="item-title task-title" title="' + esc(t.title) + '">' + esc(t.title) + '</div>' +
    '<div class="item-meta task-meta">' +
    (t.phase_id && (currentProjectPhases.find(p => p.id === t.phase_id) || {}).name ? '<span class="task-phase">' + esc((currentProjectPhases.find(p => p.id === t.phase_id) || {}).name) + '</span>' : "") +
    '<span class="task-priority ' + PRIORITY_CLASS[t.priority] + '">' + PRIORITY_LABEL[t.priority] + '</span>' +
    (t.due_date ? '<span class="task-due' + (overdue ? " overdue" : "") + '">' + icon("calendar") + ' ' + dmy(t.due_date) + (overdue ? " · Vencida" : "") + '</span>' : "") +
    '</div>' +
    '</div>' +
    '<div class="item-side task-side">' +
    '<span class="badge badge-' + t.status + '">' + (TASK_STATUS_LABEL[t.status] || t.status) + '</span>' +
    (t.assignee_id ? '<span class="task-assignee"><span class="task-avatar">' + esc(assigneeInitials(t.assignee_id)) + '</span>' + esc(assigneeLabel(t.assignee_id)) + '</span>' : "") +
    (hoursText ? '<div class="task-hours">' + icon("clock") + ' ' + esc(hoursText) + '</div>' : "") +
    '</div>' +
    '</div>';
}

/* ---------- Milestones ---------- */
function renderMilestones(milestones) {
  const list = $("#milestoneList"), empty = $("#milestoneEmpty");
  const data = milestones || currentProjectMilestones;
  if (!data.length) { list.innerHTML = ""; empty.classList.remove("hidden"); return; }
  empty.classList.add("hidden");
  list.innerHTML = data.map(ms => milestoneItemHTML(ms)).join("");
  attachMilestoneEvents();
}

function milestoneItemHTML(ms) {
  const completed = !!ms.completed_at;
  const overdue = !completed && isOverdue(ms.due_date);
  return '<div class="item milestone-item' + (completed ? " completed" : "") + '" data-id="' + esc(ms.id) + '">' +
    '<div class="milestone-dot" style="background:' + (completed ? "var(--green)" : (overdue ? "var(--red)" : "var(--brand)")) + '"></div>' +
    '<div class="item-main milestone-main">' +
    '<div class="item-title milestone-name">' + esc(ms.name) + '</div>' +
    (ms.description ? '<div class="item-meta milestone-desc">' + esc(ms.description) + '</div>' : "") +
    '<div class="milestone-date' + (overdue ? " overdue" : "") + '">' + icon("flag") + ' ' + dmy(ms.due_date) + (completed ? ' · Completado: ' + dmy(ms.completed_at) : "") + '</div>' +
    '</div>' +
    '<div class="item-side milestone-actions">' +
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
    myTasksCache = allTasks;
    renderMyTasksList(allTasks);
  } catch (e) { toast(e.message, true); }
}

function renderMyTasks() { renderMyTasksList(myTasksCache); }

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
  $$("#myTaskList .my-task-item").forEach(el => el.addEventListener("click", () => { showProjectDetail(el.dataset.project); setTimeout(() => openTaskSheet(el.dataset.id), 300); }));
}

function myTaskItemHTML(t) {
  const overdue = isOverdue(t.due_date) && t.status !== "done";
  return '<div class="item my-task-item" data-id="' + esc(t.id) + '" data-project="' + esc(t.project_id) + '">' +
    '<div class="task-bar bar-' + esc(t.status) + '"></div>' +
    '<div class="item-main my-task-main">' +
    '<div class="item-title my-task-title" title="' + esc(t.title) + '">' + esc(t.title) + '</div>' +
    '<div class="my-task-project" style="color:' + esc(t.project_color) + '">' + esc(t.project_name) + '</div>' +
    '<div class="item-meta my-task-meta">' +
    '<span class="task-priority ' + PRIORITY_CLASS[t.priority] + '">' + PRIORITY_LABEL[t.priority] + '</span>' +
    (t.due_date ? '<span class="my-task-due' + (overdue ? " overdue" : "") + '">' + icon("calendar") + ' ' + dmy(t.due_date) + (overdue ? ' · Vencida' : '') + '</span>' : "") +
    '</div>' +
    '</div>' +
    '<div class="item-side task-side"><span class="badge badge-' + t.status + '">' + (TASK_STATUS_LABEL[t.status] || t.status) + '</span></div>' +
    '</div>';
}

/* ---------- Sheets: Project ---------- */
function openProjectSheet() {
  editingProject = null;
  resetSheetForm("projectSheet");
  $("#projectSheetTitle").textContent = "Nuevo proyecto";
  $("#btnDeleteProject").classList.add("hidden");
  $("#btnSaveProject").textContent = "Guardar proyecto";
  $("#prjStart").value = todayISO();
  $("#prjColor").value = "#0f766e";
  $("#prjStatus").value = "active";
  openSheet("projectSheet");
}

function openEditProjectSheet(pid) {
  const p = projectsCache.find(x => x.id === pid) || (currentProject && currentProject.id === pid ? currentProject : null) || currentProject;
  if (!p) return;
  editingProject = p.id;
  resetSheetForm("editProjectSheet");
  $("#eprjName").value = p.name;
  $("#eprjDesc").value = p.description || "";
  $("#eprjStart").value = p.start_date || "";
  $("#eprjEnd").value = p.end_date || "";
  $("#eprjColor").value = p.color || "#0f766e";
  $("#eprjStatus").value = p.status || "active";
  openSheet("editProjectSheet");
}

async function saveProject(e) {
  e.preventDefault();
  const name = $("#prjName").value.trim();
  if (!name) return;
  const payload = {
    name, description: $("#prjDesc").value.trim(), status: $("#prjStatus").value,
    start_date: $("#prjStart").value, end_date: $("#prjEnd").value,
    color: $("#prjColor").value,
  };
  try {
    await api("/erp/api/modules/proyectos/projects", { method: "POST", body: payload });
    toast("Proyecto creado");
    closeSheet("projectSheet");
    await loadProjects();
  } catch (err) { showErr("prjErr", err); toast(err.message, true); }
}

async function saveEditProject(e) {
  e.preventDefault();
  if (!editingProject) return;
  const name = $("#eprjName").value.trim();
  if (!name) return;
  const payload = {
    name, description: $("#eprjDesc").value.trim(), status: $("#eprjStatus").value,
    start_date: $("#eprjStart").value, end_date: $("#eprjEnd").value,
    color: $("#eprjColor").value,
  };
  try {
    await api("/erp/api/modules/proyectos/projects/" + editingProject, { method: "PATCH", body: payload });
    toast("Proyecto actualizado");
    closeSheet("editProjectSheet");
    await loadProjects();
    if (currentProject && currentProject.id === editingProject) showProjectDetail(editingProject);
  } catch (err) { showErr("eprjErr", err); toast(err.message, true); }
}

async function deleteProject(pid) {
  if (!pid) return;
  const ok = await confirmDialog({ title: "Eliminar proyecto", message: "Se eliminarán todas sus fases, tareas, hitos y registros de tiempo. ¿Continuar?", danger: true });
  if (!ok) return;
  try {
    await api("/erp/api/modules/proyectos/projects/" + pid, { method: "DELETE" });
    closeSheet("projectSheet");
    closeSheet("editProjectSheet");
    toast("Proyecto eliminado");
    await loadProjects();
    if (currentProject && currentProject.id === pid) showView("projects");
  } catch (err) { toast(err.message, true); }
}

/* ---------- Sheets: Phase ---------- */
function openPhaseSheet() {
  editingPhase = null;
  resetSheetForm("phaseSheet");
  $("#phaseSheetTitle").textContent = "Nueva fase";
  openSheet("phaseSheet");
}

async function savePhase(e) {
  e.preventDefault();
  const name = $("#phName").value.trim();
  if (!name) return;
  const payload = { name, description: $("#phDesc").value.trim(), start_date: $("#phStart").value, end_date: $("#phEnd").value };
  try {
    await api("/erp/api/modules/proyectos/projects/" + currentProject.id + "/phases", { method: "POST", body: payload });
    toast("Fase creada");
    closeSheet("phaseSheet");
    await loadProjectDetail(currentProject.id);
  } catch (err) { showErr("phErr", err); toast(err.message, true); }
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
  } catch (err) { showErr("ephErr", err); toast(err.message, true); }
}

function openEditPhaseSheet(pid) {
  const ph = currentProjectPhases.find(x => x.id === pid);
  if (!ph) return;
  editingPhase = ph.id;
  resetSheetForm("editPhaseSheet");
  $("#ephName").value = ph.name;
  $("#ephDesc").value = ph.description || "";
  $("#ephStart").value = ph.start_date || "";
  $("#ephEnd").value = ph.end_date || "";
  $("#ephStatus").value = ph.status || "pending";
  openSheet("editPhaseSheet");
}

async function deletePhase(pid) {
  if (!pid) return;
  const ok = await confirmDialog({ title: "Eliminar fase", message: "Las tareas de esta fase quedarán sin fase. ¿Continuar?", danger: true });
  if (!ok) return;
  try {
    await api("/erp/api/modules/proyectos/phases/" + pid, { method: "DELETE" });
    closeSheet("editPhaseSheet");
    toast("Fase eliminada");
    await loadProjectDetail(currentProject.id);
  } catch (err) { showErr("ephErr", err); toast(err.message, true); }
}

/* ---------- Sheets: Task ---------- */
function openTaskSheet(taskId, phaseId) {
  editingTask = taskId || null;
  resetSheetForm("taskSheet");
  // Cargar fases para el select
  const phaseSelect = $("#tskPhase");
  phaseSelect.innerHTML = '<option value="">— Sin fase —</option>' + currentProjectPhases.map(p => '<option value="' + esc(p.id) + '">' + esc(p.name) + '</option>').join("");
  if (phaseId) phaseSelect.value = phaseId;
  // Cargar usuarios: yo siempre; el resto solo si /api/users respondió (admin)
  const assigneeSelect = $("#tskAssignee");
  let assigneeOptions = '<option value="">— Sin asignar —</option><option value="' + esc(me.id) + '">' + esc(me.name || me.username) + ' (yo)</option>';
  Object.keys(usersCache).filter(id => id !== me.id).forEach(id => { assigneeOptions += '<option value="' + esc(id) + '">' + esc(usersCache[id]) + '</option>'; });
  const currentAssignee = taskId ? ((currentProjectTasks.find(x => x.id === taskId) || {}).assignee_id || "") : "";
  if (currentAssignee && currentAssignee !== me.id && !usersCache[currentAssignee]) {
    assigneeOptions += '<option value="' + esc(currentAssignee) + '">' + esc(assigneeLabel(currentAssignee)) + '</option>';
  }
  assigneeSelect.innerHTML = assigneeOptions;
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
      $("#taskSheetTitle").textContent = "Editar tarea";
      $("#btnDeleteTask").classList.remove("hidden");
    }
  } else {
    $("#taskSheetTitle").textContent = "Nueva tarea";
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
  } catch (err) { showErr("tskErr", err); toast(err.message, true); }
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
  const ms = currentProjectMilestones.find(x => x.id === msId);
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
  } catch (err) { showErr("msErr", err); toast(err.message, true); }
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
  } catch (err) { showErr("emsErr", err); toast(err.message, true); }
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
  } catch (err) { showErr("teErr", err); toast(err.message, true); }
}

