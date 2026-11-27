// One editorial block: a label and title on the left, the working content on the right,
// separated from the next block by a hairline. Stacks into one column on narrow screens.

interface Props {
  label: string;
  title: React.ReactNode;
  intro?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}

export function Section({ label, title, intro, className, children }: Props) {
  return (
    <section className={`block ${className ?? ""}`}>
      <div className="block-head">
        <span className="eyebrow">{label}</span>
        <h2>{title}</h2>
        {intro && <div className="block-intro">{intro}</div>}
      </div>
      <div className="block-body">{children}</div>
    </section>
  );
}
