import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { BrandMark, Icon } from "../components/Icon";
import { Status, fail, type StatusMsg } from "../components/Status";
import type { AuthUser } from "../types";

// Shown instead of the app until someone logs in. "Create an account" switches to the sign-up
// form when the server allows it (SIGNUP_ENABLED), asking for the sign-up code if one is set
// (SIGNUP_CODE). The first account still comes from ADMIN_USERNAME / ADMIN_PASSWORD in .env.

const USERNAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$/;

interface Props {
  expired: boolean;
  onLoggedIn: (u: AuthUser) => void;
}

export function LoginPage({ expired, onLoggedIn }: Props) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [signup, setSignup] = useState<{ enabled: boolean; code_required: boolean } | null>(null);

  useEffect(() => {
    api
      .signupInfo()
      .then(setSignup)
      .catch(() => setSignup(null));
  }, []);

  return (
    <main className="login-page">
      {mode === "login" ? (
        <LoginForm
          expired={expired}
          onLoggedIn={onLoggedIn}
          onSignup={signup?.enabled ? () => setMode("signup") : undefined}
        />
      ) : (
        <SignupForm
          codeRequired={signup?.code_required ?? false}
          onLoggedIn={onLoggedIn}
          onLogin={() => setMode("login")}
        />
      )}
    </main>
  );
}

function Brand() {
  return (
    <div className="login-brand">
      <BrandMark />
      <span className="brand-name">Meetcap</span>
    </div>
  );
}

function LoginForm({ expired, onLoggedIn, onSignup }: Props & { onSignup?: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(
    expired ? fail("Your session ended. Log in again.") : null,
  );

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password) return setStatus(fail("Enter your username and password."));
    setBusy(true);
    setStatus(null);
    try {
      const res = await api.login(username.trim(), password);
      onLoggedIn(res.user);
    } catch (err) {
      setStatus(fail(errorMessage(err)));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="login-card" onSubmit={submit} aria-labelledby="login-title">
      <Brand />
      <h1 id="login-title" className="login-title">
        {"Log In"}
      </h1>
      <label>
        {"Username"}
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          autoFocus
          maxLength={64}
        />
      </label>
      <div className="field">
        <label htmlFor="login-password">{"Password"}</label>
        <div className="password-field">
          <input
            id="login-password"
            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={256}
          />
          <button
            type="button"
            className="password-toggle"
            onClick={() => setShowPassword((v) => !v)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            data-tip={showPassword ? "Hide password" : "Show password"}
          >
            <Icon name={showPassword ? "eyeOff" : "eye"} size={20} />
          </button>
        </div>
      </div>
      <button type="submit" disabled={busy}>
        {busy ? "Logging in…" : "Log in"}
      </button>
      <Status msg={status} />
      <p className="muted small login-note">
        {onSignup ? (
          <>
            {"No account? "}
            <button type="button" className="link-btn" onClick={onSignup}>
              {"Create one"}
            </button>
          </>
        ) : (
          "No account? Ask your admin to make one for you."
        )}
      </p>
    </form>
  );
}

function SignupForm({
  codeRequired,
  onLoggedIn,
  onLogin,
}: {
  codeRequired: boolean;
  onLoggedIn: (u: AuthUser) => void;
  onLogin: () => void;
}) {
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const user = username.trim();
    if (!name.trim()) return setStatus(fail("Enter your name."));
    if (!USERNAME_RE.test(user)) {
      return setStatus(fail("Use 3–32 letters, numbers, dots, underscores or dashes for the username."));
    }
    if (password.length < 8) return setStatus(fail("Use at least 8 characters for the password."));
    if (password !== again) return setStatus(fail("The two passwords do not match."));
    if (codeRequired && !code.trim()) return setStatus(fail("Enter the sign-up code."));
    setBusy(true);
    setStatus(null);
    try {
      const res = await api.signup(user, name.trim(), password, code.trim());
      onLoggedIn(res.user);
    } catch (err) {
      setStatus(fail(errorMessage(err)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="login-card" onSubmit={submit} aria-labelledby="signup-title">
      <Brand />
      <h1 id="signup-title" className="login-title">
        {"Create Account"}
      </h1>
      <label>
        {"Your name"}
        <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" autoFocus maxLength={50} />
      </label>
      <label>
        {"Username"}
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={32}
          aria-describedby="signup-username-hint"
        />
        <span id="signup-username-hint" className="muted small">
          {"3–32 letters, numbers, . _ -"}
        </span>
      </label>
      <label>
        {"Password (8+ characters)"}
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          maxLength={256}
        />
      </label>
      <label>
        {"Password again"}
        <input
          type="password"
          value={again}
          onChange={(e) => setAgain(e.target.value)}
          autoComplete="new-password"
          maxLength={256}
        />
      </label>
      {codeRequired && (
        <label>
          {"Sign-up code"}
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            maxLength={200}
            aria-describedby="signup-code-hint"
          />
          <span id="signup-code-hint" className="muted small">
            {"Ask whoever shared this app with you."}
          </span>
        </label>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Creating…" : "Create account"}
      </button>
      <Status msg={status} />
      <p className="muted small login-note">
        {"Already have an account? "}
        <button type="button" className="link-btn" onClick={onLogin}>
          {"Log in"}
        </button>
      </p>
    </form>
  );
}
