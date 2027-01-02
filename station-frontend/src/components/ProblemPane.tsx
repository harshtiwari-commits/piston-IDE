import type { ReactNode } from "react";
import type { StationPayload } from "../lib/api";

/** Minimal inline formatting: **bold** and `code`. Everything else is text. */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("**")) {
      parts.push(<strong key={`${keyPrefix}-${i++}`}>{tok.slice(2, -2)}</strong>);
    } else {
      parts.push(<code key={`${keyPrefix}-${i++}`}>{tok.slice(1, -1)}</code>);
    }
    last = m.index + tok.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

/**
 * Render a problem statement (plain text / light markdown) without ever
 * injecting raw HTML. Supports headings, fenced code, lists, and
 * paragraphs — enough for organiser-authored statements.
 */
export function Statement({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("```")) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        buf.push(lines[i]);
        i++;
      }
      i++; // closing fence (or EOF)
      blocks.push(
        <pre key={key++} className="statement-code">
          {buf.join("\n")}
        </pre>,
      );
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = heading[1].length;
      const content = renderInline(heading[2], `h${key}`);
      if (level <= 2) blocks.push(<h3 key={key++}>{content}</h3>);
      else blocks.push(<h4 key={key++}>{content}</h4>);
      i++;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(
          <li key={`li-${key}-${items.length}`}>
            {renderInline(lines[i].replace(/^\s*[-*]\s+/, ""), `li${key}-${items.length}`)}
          </li>,
        );
        i++;
      }
      blocks.push(<ul key={key++}>{items}</ul>);
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(
          <li key={`oi-${key}-${items.length}`}>
            {renderInline(lines[i].replace(/^\s*\d+[.)]\s+/, ""), `oi${key}-${items.length}`)}
          </li>,
        );
        i++;
      }
      blocks.push(<ol key={key++}>{items}</ol>);
      continue;
    }
    if (line.trim() === "") {
      i++;
      continue;
    }
    // Paragraph: gather consecutive non-empty, non-special lines.
    const buf: string[] = [line];
    i++;
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].trim().startsWith("```") &&
      !/^(#{1,4})\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      buf.push(lines[i]);
      i++;
    }
    blocks.push(<p key={key++}>{renderInline(buf.join("\n"), `p${key}`)}</p>);
  }
  return <div className="statement">{blocks}</div>;
}

export function ProblemPane({ payload }: { payload: StationPayload }) {
  const p = payload.problem;
  return (
    <div className="problem-pane">
      <div className="problem-meta">
        <span className="chip">{p.type === "debugging" ? "Debugging" : "Programming"}</span>
        <span className="chip">{p.points} pts</span>
        <span className="chip">⏱ {(p.time_limit_ms / 1000).toFixed(p.time_limit_ms % 1000 ? 2 : 0)}s / test</span>
        <span className="chip">RAM {Math.round(p.memory_limit_bytes / (1024 * 1024))} MB</span>
      </div>
      <h2 className="problem-title">{p.title || "Problem"}</h2>
      <Statement text={p.statement} />

      {payload.public_tests.length > 0 && (
        <>
          <h3 className="section-heading">Sample tests</h3>
          {payload.public_tests.map((t, idx) => (
            <div key={t.id} className="sample-test">
              <div className="sample-test-head">Sample {idx + 1}</div>
              <div className="sample-io-label">Input</div>
              <pre className="io-block">{t.input || "(empty)"}</pre>
              <div className="sample-io-label">Expected output</div>
              <pre className="io-block">{t.expected_output || "(empty)"}</pre>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
