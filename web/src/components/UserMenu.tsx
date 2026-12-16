import { useAuth } from "../auth";
import { Icon } from "./Icon";

/** Header: who is logged in (opens Settings ▸ Profile) and a log-out button. */
export function UserMenu({ onProfile }: { onProfile: () => void }) {
  const { user, logout } = useAuth();
  const initial = (user.display_name || user.username).trim().charAt(0).toUpperCase() || "?";
  return (
    <div className="user-menu">
      <button
        type="button"
        className="user-chip"
        onClick={onProfile}
        title={`${user.display_name} (${user.username}) — Profile`}
        aria-label={`Profile of ${user.display_name}`}
      >
        <span className="user-initial" aria-hidden="true">
          {initial}
        </span>
        <span className="user-name">{user.display_name}</span>
      </button>
      <button type="button" className="logout-btn" onClick={logout} aria-label="Log out" title="Log out">
        <Icon name="logout" size={18} />
      </button>
    </div>
  );
}
