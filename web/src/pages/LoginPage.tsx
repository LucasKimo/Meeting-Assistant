import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { ClearablePassword } from "../components/ClearablePassword";
import { BrandMark, Icon } from "../components/Icon";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import { passwordProblem } from "../passwordRules";
import type { AuthUser } from "../types";

// Shown instead of the app until someone logs in. "Create an account" switches to the sign-up
// form when the server allows it (SIGNUP_ENABLED), asking for the sign-up code if one is set
// (SIGNUP_CODE). The first account still comes from ADMIN_USERNAME / ADMIN_PASSWORD in .env.

const USERNAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$/;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const RESEND_GAP = 60; // seconds; matches auth_store.RESEND_GAP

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
  // After a submit with blanks: each field still empty gets a red border (gone as soon as it is filled).
  const [flagEmpty, setFlagEmpty] = useState(false);
  const red = (empty: boolean) => (flagEmpty && empty ? true : undefined);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password) {
      setFlagEmpty(true);
      return setStatus(fail("Enter your username or email and your password."));
    }
    setFlagEmpty(false);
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
        {"Username or email"}
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          autoFocus
          maxLength={254}
          aria-invalid={red(!username.trim())}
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
            aria-invalid={red(!password)}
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
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  // Set once the form is sent: the server mailed a code to this address.
  const [sentTo, setSentTo] = useState<string | null>(null);
  // After a submit with blanks: every field still empty gets a red border (gone as soon as it is filled).
  const [flagEmpty, setFlagEmpty] = useState(false);
  const empty = {
    username: !username.trim(),
    email: !email.trim(),
    password: !password,
    again: !again,
    code: codeRequired && !code.trim(),
  };
  const red = (field: keyof typeof empty) => (flagEmpty && empty[field] ? true : undefined);

  if (sentTo) {
    return (
      <VerifyEmail
        email={sentTo}
        onLoggedIn={onLoggedIn}
        onBack={() => {
          setSentTo(null);
          setStatus(null);
        }}
      />
    );
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const user = username.trim();
    const mail = email.trim();
    if (Object.values(empty).some(Boolean)) {
      setFlagEmpty(true);
      return setStatus(fail("Please fill out these fields"));
    }
    setFlagEmpty(false);
    if (!USERNAME_RE.test(user)) {
      return setStatus(fail("Use 3–32 letters, numbers, dots, underscores or dashes for the username."));
    }
    if (!EMAIL_RE.test(mail)) return setStatus(fail("Enter a valid email address (e.g. name@example.com)."));
    const problem = passwordProblem(password, user);
    if (problem) return setStatus(fail(problem));
    if (password !== again) return setStatus(fail("Passwords do not match"));
    setBusy(true);
    setStatus(null);
    try {
      const res = await api.signup(user, mail, password, code.trim());
      setSentTo(res.email);
    } catch (err) {
      setStatus(fail(errorMessage(err)));
    } finally {
      setBusy(false);
    }
  }

  return (
    // noValidate: no browser popup for the email field ("include an '@'"); submit() checks it and
    // shows our own message in the Status box like every other field.
    <form className="login-card" onSubmit={submit} aria-labelledby="signup-title" noValidate>
      <Brand />
      <h1 id="signup-title" className="login-title">
        {"Create Account"}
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
          maxLength={32}
          aria-invalid={red("username")}
        />
      </label>
      <label>
        {"Email"}
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="email"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={254}
          aria-invalid={red("email")}
        />
      </label>
      <label>
        {"Password (8+ characters)"}
        <ClearablePassword
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          maxLength={256}
          aria-invalid={red("password")}
        />
      </label>
      <label>
        {"Confirm password"}
        <ClearablePassword
          value={again}
          onChange={setAgain}
          autoComplete="new-password"
          maxLength={256}
          aria-invalid={red("again")}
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
            aria-invalid={red("code")}
          />
          <span id="signup-code-hint" className="muted small">
            {"Ask whoever shared this app with you."}
          </span>
        </label>
      )}
      <button type="submit" disabled={busy}>
        {busy ? "Sending code…" : "Create account"}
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

// Step 2 of sign-up: type the 6-digit code from the email. The account exists only after this.
function VerifyEmail({
  email,
  onLoggedIn,
  onBack,
}: {
  email: string;
  onLoggedIn: (u: AuthUser) => void;
  onBack: () => void;
}) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [wait, setWait] = useState(RESEND_GAP);

  useEffect(() => {
    if (wait <= 0) return;
    const t = window.setTimeout(() => setWait((w) => w - 1), 1000);
    return () => window.clearTimeout(t);
  }, [wait]);

  async function verify(e: React.FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code)) return setStatus(fail("Enter the 6-digit code from the email."));
    setBusy(true);
    setStatus(null);
    try {
      const res = await api.verifySignup(email, code);
      onLoggedIn(res.user);
    } catch (err) {
      setStatus(fail(errorMessage(err)));
      setCode("");
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setStatus(null);
    try {
      await api.resendSignup(email);
      setCode("");
      setWait(RESEND_GAP);
      setStatus(ok("A new code is on its way."));
    } catch (err) {
      setStatus(fail(errorMessage(err)));
    }
  }

  return (
    <form className="login-card" onSubmit={verify} aria-labelledby="verify-title">
      <Brand />
      <h1 id="verify-title" className="login-title">
        {"Check Your Email"}
      </h1>
      <p className="muted small">
        {"We sent a 6-digit code to "}
        <strong>{email}</strong>
        {". It is valid for 10 minutes."}
      </p>
      <label>
        {"Verification code"}
        <input
          className="code-input"
          value={code}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
          inputMode="numeric"
          autoComplete="one-time-code"
          autoFocus
          maxLength={6}
          placeholder="000000"
        />
      </label>
      <button type="submit" disabled={busy || code.length !== 6}>
        {busy ? "Verifying…" : "Verify"}
      </button>
      <Status msg={status} />
      <p className="muted small login-note">
        {"No email? Check your spam folder, or "}
        <button type="button" className="link-btn" onClick={resend} disabled={wait > 0}>
          {wait > 0 ? `resend code (${wait}s)` : "resend code"}
        </button>
        {". "}
        <button type="button" className="link-btn" onClick={onBack}>
          {"Use a different email"}
        </button>
      </p>
    </form>
  );
}
