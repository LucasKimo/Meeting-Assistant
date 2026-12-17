import { useRef, type InputHTMLAttributes } from "react";
import { Icon } from "./Icon";

// A password field with an "x" button inside on the right. The button shows only while the field has
// text; pressing it empties the field and puts the cursor back in it. Only on password fields (their
// text is hidden, so retyping beats editing): Create Account and Settings ▸ Change Password. Not on
// the login form, which has the show/hide eye there instead.

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "onChange"> & {
  value: string;
  onChange: (value: string) => void;
};

export function ClearablePassword({ value, onChange, ...rest }: Props) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className="password-field">
      <input ref={input} type="password" value={value} onChange={(e) => onChange(e.target.value)} {...rest} />
      {value && (
        <button
          type="button"
          className="password-toggle"
          onClick={() => {
            onChange("");
            input.current?.focus();
          }}
          aria-label="Clear password"
          data-tip="Clear"
        >
          <Icon name="x" size={18} />
        </button>
      )}
    </div>
  );
}
