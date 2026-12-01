import { useEffect, useId, useRef, useState } from "react";
import { Icon } from "./Icon";

export interface NavMenuItem {
  key: string;
  label: string;
  href: string;
  current: boolean;
  onClick: (e: React.MouseEvent) => void;
}

/**
 * A header tab that opens a short list of links (disclosure pattern: a button + a list).
 * With a mouse it also opens on hover and closes shortly after the pointer leaves (the short delay
 * lets the pointer cross the gap to the list). Touch and keyboard use the button as before.
 * Closes on outside click, Escape (focus returns to the button), focus leaving, or picking a link.
 */
export function NavMenu({ label, items }: { label: string; items: NavMenuItem[] }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listId = useId();
  const active = items.some((i) => i.current);
  // Opened by hovering: leaving with the mouse closes it again.
  const hoverOpened = useRef(false);
  const closeTimer = useRef<number | null>(null);

  function cancelClose() {
    if (closeTimer.current != null) window.clearTimeout(closeTimer.current);
    closeTimer.current = null;
  }

  useEffect(() => cancelClose, []);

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

  return (
    <div
      className="nav-menu"
      ref={rootRef}
      onPointerEnter={(e) => {
        if (e.pointerType !== "mouse") return;
        cancelClose();
        if (!open) {
          hoverOpened.current = true;
          setOpen(true);
        }
      }}
      onPointerLeave={(e) => {
        if (e.pointerType !== "mouse" || !hoverOpened.current) return;
        cancelClose();
        closeTimer.current = window.setTimeout(() => {
          hoverOpened.current = false;
          setOpen(false);
        }, 200);
      }}
      onBlur={(e) => {
        if (!rootRef.current?.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        className={`nav-link nav-menu-button ${active ? "active" : ""}`}
        aria-expanded={open}
        aria-controls={listId}
        onClick={(e) => {
          // Always a toggle: a click on Meetings closes the list even when hovering opened it.
          // It stays closed while the pointer is still here; it reopens on the next hover.
          // Opened again by a mouse click (detail > 0; keyboard is 0), it closes on leaving like a hover.
          cancelClose();
          hoverOpened.current = !open && e.detail > 0;
          setOpen(!open);
        }}
      >
        {label}
        <Icon name="chevron" size={12} className="nav-menu-chevron" />
      </button>
      <ul id={listId} className={`nav-menu-list ${open ? "open" : ""}`}>
        {items.map((item) => (
          <li key={item.key}>
            <a
              href={item.href}
              className="nav-menu-item"
              aria-current={item.current ? "page" : undefined}
              onClick={(e) => {
                cancelClose();
                hoverOpened.current = false;
                setOpen(false);
                item.onClick(e);
              }}
            >
              {item.label}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
