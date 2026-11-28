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
 * Closes on outside click, Escape (focus returns to the button), focus leaving, or picking a link.
 */
export function NavMenu({ label, items }: { label: string; items: NavMenuItem[] }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listId = useId();
  const active = items.some((i) => i.current);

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
        onClick={() => setOpen((o) => !o)}
      >
        {label}
        <Icon name="chevron" size={14} className="nav-menu-chevron" />
      </button>
      <ul id={listId} className="nav-menu-list" hidden={!open}>
        {items.map((item) => (
          <li key={item.key}>
            <a
              href={item.href}
              className="nav-menu-item"
              aria-current={item.current ? "page" : undefined}
              onClick={(e) => {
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
