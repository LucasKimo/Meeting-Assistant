import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { AuthGate } from "./auth";
import "./styles.css";
import { applyTheme, watchSystemTheme } from "./prefs";

applyTheme();
watchSystemTheme();

// Browsers without the :open selector: mark a <select> while its list is open (data-open), so the
// stylesheet can turn its chevron up. A press opens or closes the list; picking, Escape, Enter,
// Tab or leaving the box closes it.
let canMatchOpen = false;
try {
  canMatchOpen = CSS.supports("selector(:open)");
} catch {
  canMatchOpen = false;
}
if (!canMatchOpen) {
  const closeSelect = (el: EventTarget | null) => {
    if (el instanceof HTMLSelectElement) el.removeAttribute("data-open");
  };
  document.addEventListener("mousedown", (e) => {
    const el = e.target;
    if (!(el instanceof HTMLSelectElement) || el.multiple || el.disabled) return;
    el.toggleAttribute("data-open");
  });
  document.addEventListener("change", (e) => closeSelect(e.target));
  document.addEventListener("focusout", (e) => closeSelect(e.target));
  document.addEventListener("keydown", (e) => {
    if (e.target instanceof HTMLSelectElement && ["Escape", "Enter", "Tab"].includes(e.key)) closeSelect(e.target);
  });
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthGate>
      <App />
    </AuthGate>
  </StrictMode>,
);
