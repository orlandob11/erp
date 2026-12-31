"use strict";
/* =====================================================================
   PLANTILLA DE MÓDULO — lógica propia mínima.
   El kit del núcleo ya provee: $, $$, esc, icon, api(), toast(), openSheet/
   closeSheet, confirmDialog/promptDialog, undoableDelete(), ERP._layers,
   ERP.modal/drawer/menu/popover, ERP.datePicker/calendar, ERP.dataTable,
   ERP.combobox, ERP.fileDrop, ERP.colorPicker, ERP.setupSheetDrag, etc.
   No copies componentes del kit a este archivo: úsalo por API.
   ===================================================================== */
const API = "/erp/api/modules/mimodulo"; // <-- la de tu modulo

/* ---------- tab-bar dinamico: delega en el kit del nucleo ---------- */
function setActiveTab(id) { ERP.setActiveTab(id); }
function renderModuleTabbar() { if (window.ERP) ERP.setActiveModuleTab(ERP.getActiveTab()); }

/* ---------- demo de la plantilla (borra al copiar) ---------- */
async function init() {
  try { await api("/erp/api/me"); }
  catch (e) { location.href = "/erp/"; return; }
  const picker = ERP.datePicker($("#demoCal"), { value: $("#demoCal").value || "" });
  ERP.initModuleTabs({
    tabs: [
      {id: "uno", label: "Uno", icon: "file"},
      {id: "dos", label: "Dos", icon: "list"},
    ],
    onTab: (id) => { /* cargar datos de la sección */ },
  });
  /* Atajos del Home (long-press): ?accion=<tab|accion-propia> */
  const accion = new URLSearchParams(location.search).get("accion") || "";
  if (accion && ERP.getModuleTabs().some((t) => t.id === accion)) setActiveTab(accion);
  const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
  on("#demoToast", () => toast("Guardado ✔"));
  on("#demoToastErr", () => toast("Algo salió mal", true));
  on("#demoToastUndo", () => toast("Elemento eliminado", {actionLabel: "Deshacer", onAction: () => toast("Restaurado")}));
  on("#demoSheet", () => openSheet("demoSheetEl"));
  on("#demoSheetClose", () => closeSheet("demoSheetEl"));
  on("#demoConfirm", async () => { if (await confirmDialog({title: "¿Eliminar?", message: "Esta acción no se puede deshacer.", danger: true, confirmText: "Eliminar"})) toast("Confirmado"); });
  on("#demoPrompt", async () => { const v = await promptDialog({title: "Nueva clave", label: "Clave temporal", password: true, required: false}); if (v !== null) toast("Valor: " + v); });
  on("#demoCalBtn", () => picker.open());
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
