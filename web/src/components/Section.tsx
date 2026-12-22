// One editorial block: a short head (label, title, intro) above the working content,
// on a white card. The content uses the full width.

interface Props {
  label?: string;
  /** Leave out label, title and intro when the page heading already names the card. */
  title?: React.ReactNode;
  intro?: React.ReactNode;
  /** Shown above the head (label, title), e.g. All Meetings' search and filters. */
  top?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}

export function Section({ label, title, intro, top, className, children }: Props) {
  return (
    <section className={`block ${className ?? ""}`}>
      {top}
      {(label || title || intro) && (
        <div className="block-head">
          {label && <span className="eyebrow">{label}</span>}
          {title && <h2>{title}</h2>}
          {intro && <div className="block-intro">{intro}</div>}
        </div>
      )}
      <div className="block-body">{children}</div>
    </section>
  );
}
