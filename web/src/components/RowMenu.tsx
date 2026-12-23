import { useEffect, useId, useRef, useState } from "react";
import { Icon, type IconName } from "./Icon";

export interface RowMenuItem {
  label: string;
  icon?: IconName;
  danger?: boolean;
  onSelect: () => void;
}

/** A "…" button at the end of a list row that opens a small menu (e.g. Edit · Remove).
 *  Same look as the header account menu. Closes on outside click, Escape or leaving by Tab. */
export function RowMenu({
  items,
  label,
}: {
  items: RowMenuItem[];
  label: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listId = useId();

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
      className="row-menu"
      ref={rootRef}
      onBlur={(e) => {
        if (!rootRef.current?.contains(e.relatedTarget as Node | null))
          setOpen(false);
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        className="ghost icon-only row-menu-button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={listId}
        aria-haspopup="menu"
        aria-label={label}
        title={"More"}
      >
        <Icon name="more" size={18} />
      </button>
      <div
        id={listId}
        role="menu"
        className={`nav-menu-list user-menu-list row-menu-list ${open ? "open" : ""}`}
      >
        {items.map((item) => (
          <button
            key={item.label}
            type="button"
            role="menuitem"
            className={`nav-menu-item ${item.danger ? "user-menu-logout" : ""}`}
            onClick={() => {
              setOpen(false);
              item.onSelect();
            }}
          >
            {item.icon && <Icon name={item.icon} size={16} />}
            {item.label}
          </button>
        ))}
      </div>
    </div>
  );
}
