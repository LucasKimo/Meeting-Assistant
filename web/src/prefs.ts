// Settings kept in this browser (localStorage): theme, output language and the user's profile.
// Nothing here goes to the backend except the language, which rides on every request as X-Lang.

export type ThemePref = "system" | "light" | "dark";
export type LangPref = "en" | "ko";
export interface Profile {
  /** Old browser-only name; the account's display name (Settings ▸ Profile) replaced it. */
  name: string;
  /** The saved speaker (Settings ▸ Speakers) that is the user's own voice; picked by default in new meetings. */
  speakerId: number | null;
}

const KEY = { theme: "pref.theme", lang: "pref.lang", profile: "pref.profile" } as const;

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // storage blocked: defaults
  }
}

function write(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // storage blocked: the choice lasts until reload
  }
  window.dispatchEvent(new Event("prefs-change"));
}

/* ---------- Theme ---------- */

export function getTheme(): ThemePref {
  const v = read(KEY.theme);
  return v === "light" || v === "dark" ? v : "system";
}

const darkQuery = () => window.matchMedia("(prefers-color-scheme: dark)");

/** Put the resolved theme on <html data-theme>; the stylesheet keys its dark colors on it. */
export function applyTheme(pref: ThemePref = getTheme()) {
  const dark = pref === "dark" || (pref === "system" && darkQuery().matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#1b1b1a" : "#f8f8f7");
}

export function setTheme(pref: ThemePref) {
  write(KEY.theme, pref);
  applyTheme(pref);
}

/** Follow the OS while the theme is "system". Call once at start. */
export function watchSystemTheme() {
  darkQuery().addEventListener("change", () => {
    if (getTheme() === "system") applyTheme("system");
  });
}

/* ---------- Language ---------- */

export function getLang(): LangPref {
  return read(KEY.lang) === "ko" ? "ko" : "en";
}

export function setLang(lang: LangPref) {
  write(KEY.lang, lang);
}

/* ---------- Profile ---------- */

export function getProfile(): Profile {
  try {
    const raw = JSON.parse(read(KEY.profile) || "{}");
    return {
      name: typeof raw.name === "string" ? raw.name : "",
      speakerId: typeof raw.speakerId === "number" ? raw.speakerId : null,
    };
  } catch {
    return { name: "", speakerId: null };
  }
}

export function setProfile(profile: Profile) {
  write(KEY.profile, JSON.stringify(profile));
}
