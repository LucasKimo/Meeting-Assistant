import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, onAuthRequired } from "./api";
import { LoginPage } from "./pages/LoginPage";
import type { AuthUser } from "./types";

// Login gate (docs/06-workspaces-plan.md, step 1). Nothing of the app mounts until GET /auth/me
// says who is logged in; otherwise the login page shows. Any request that comes back 401 later
// (the session ran out, or was ended by a password change elsewhere) drops back to the login page.

interface AuthValue {
  user: AuthUser;
  /** After a profile change (e.g. a new display name). */
  setUser: (u: AuthUser) => void;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function useAuth(): AuthValue {
  const v = useContext(AuthContext);
  if (!v) throw new Error("useAuth outside AuthGate");
  return v;
}

type State = { kind: "loading" } | { kind: "out"; expired: boolean } | { kind: "in"; user: AuthUser };

export function AuthGate({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    api
      .me()
      .then((r) => setState({ kind: "in", user: r.user }))
      // 401 = not logged in. Any other failure (server down) also lands on the login page,
      // whose submit then reports the real error.
      .catch(() => setState({ kind: "out", expired: false }));
    return onAuthRequired(() => setState((s) => (s.kind === "in" ? { kind: "out", expired: true } : s)));
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } finally {
      // A fresh page drops every page's state (recordings, chats, forms) from the last user.
      window.location.reload();
    }
  }, []);

  if (state.kind === "loading") return <div className="auth-loading" aria-busy="true" />;
  if (state.kind === "out")
    return <LoginPage expired={state.expired} onLoggedIn={(user) => setState({ kind: "in", user })} />;
  return (
    <AuthContext.Provider
      value={{ user: state.user, setUser: (user) => setState({ kind: "in", user }), logout }}
    >
      {children}
    </AuthContext.Provider>
  );
}
