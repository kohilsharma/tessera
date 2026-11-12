// Reads {"html": string, "url": string} from stdin, writes {"text": string | null} or {"error": string} to stdout.
// The body of backend/src/ingestion/readability.ts `extractArticleText`, unchanged: the Python task calls this so that
// Readability, the whitespace collapse and the length floor stay the reference's own code.
// `url` is accepted and unused, as in the reference: only textContent is kept, so a base URI changes nothing.
import { Readability } from "@mozilla/readability";
import { parseHTML } from "linkedom";

// Below this an "extraction" is a consent notice, a paywall stub or a nav skeleton (ADR-0024). Same value as the reference.
const MIN_EXTRACTED_TEXT_LENGTH = 600;

function extractArticleText(html) {
  const { document } = parseHTML(html);
  const parsed = new Readability(document).parse();
  const text = parsed?.textContent?.replace(/\s+/g, " ").trim() ?? "";
  return text.length >= MIN_EXTRACTED_TEXT_LENGTH ? text : null;
}

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
try {
  const { html } = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  process.stdout.write(JSON.stringify({ text: extractArticleText(html) }));
} catch (err) {
  process.stdout.write(JSON.stringify({ error: err instanceof Error ? err.message : String(err) }));
}
