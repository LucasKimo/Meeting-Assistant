import { useEffect, useId, useRef, useState } from "react";
import { useAuth } from "../auth";
import { Icon } from "./Icon";

/** Header: who is logged in. Clicking the name opens a small menu:
 *  Profile (opens Settings ▸ Profile) · Log out. To use another account, log out and log in again
 *  (accounts are not remembered side by side). Closes on outside click, Escape or leaving by Tab. */
export function UserMenu({ onProfile }: { onProfile: () => void }) {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listId = useId();
  const initial = (user.display_name || user.username).trim().charAt(0).toUpperCase() || "?";
  // The header button shows only the first name (first word), so a long name keeps the button short.
  // The full name stays in the tooltip and at the top of the menu.
  const firstName = (user.display_name || user.username).trim().split(/\s+/)[0] || user.username;

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function pick(action: () => void) {
    setOpen(false);
    action();
  }

  return (
    <div
      className="user-menu"
      ref={rootRef}
      onBlur={(e) => {
        if (!rootRef.current?.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        className="user-chip"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={listId}
        aria-label={`Account menu for ${user.display_name}`}
        title={`${user.display_name} (${user.username})`}
      >
        <span className="user-initial" aria-hidden="true">
          {initial}
        </span>
        <span className="user-name">{firstName}</span>
        <Icon name="chevron" size={12} className="nav-menu-chevron" />
      </button>
      <div id={listId} className={`nav-menu-list user-menu-list ${open ? "open" : ""}`}>
        <div className="user-menu-who">
          <strong>{user.display_name}</strong>
          <span className="muted small">{user.username}</span>
        </div>
        <button type="button" className="nav-menu-item" onClick={() => pick(onProfile)}>
          <Icon name="user" size={16} />
          {"Profile"}
        </button>
        <button type="button" className="nav-menu-item user-menu-logout" onClick={() => pick(logout)}>
          <Icon name="logout" size={16} />
          {"Log out"}
        </button>
      </div>
    </div>
  );
}
