// Password rules for sign-up and Settings ▸ Change Password. Same rules and order as the server
// (backend/app/auth.py password_problem), which checks again; logging in is never checked, so
// passwords made under older rules still work.
//   8–32 characters · only keys of an English keyboard (ASCII 33–126: letters, numbers, special
//   characters; no spaces, Korean or emoji) · at least one number · at least one special character ·
//   not the same as the username (case ignored).

export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 32;
const SPECIALS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~";

/** The first rule the password breaks, as a message for the Status box; null when it is fine. */
export function passwordProblem(password: string, username = ""): string | null {
  const chars = Array.from(password); // emoji count as one character, like on the server
  if (chars.length < PASSWORD_MIN || chars.length > PASSWORD_MAX) {
    return `Use ${PASSWORD_MIN}–${PASSWORD_MAX} characters for the password.`;
  }
  if (/\s/.test(password)) return "Spaces are not allowed in the password.";
  if (chars.some((ch) => ch.codePointAt(0)! < 33 || ch.codePointAt(0)! > 126)) {
    return "Use only English letters, numbers and special characters (no Korean or emoji).";
  }
  if (!/[0-9]/.test(password)) return "Include at least one number in the password.";
  if (!chars.some((ch) => SPECIALS.includes(ch))) {
    return "Include at least one special character (e.g. ! @ # $ %) in the password.";
  }
  if (username && password.toLowerCase() === username.toLowerCase()) {
    return "The password must differ from the username.";
  }
  return null;
}
