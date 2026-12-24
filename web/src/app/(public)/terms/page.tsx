import Link from "next/link";

// ADR-0045: once other people use Tessera, its own terms must state use restrictions and an AI notice (Cloudflare's AI
// acceptable use policy, 6.4; DeepSeek's platform terms, 8.1). Change the date with the wording.
export default function Terms() {
  return (
    <main className="stated-page">
      <h1>Terms of use</h1>
      <p className="record-prose">
        Tessera is a preview of work in progress. It can change, stop or lose data without notice. By using it you agree
        to these terms.
      </p>

      <section className="record-section">
        <h2>AI writes part of what you read</h2>
        <p className="record-prose">
          AI models write Tessera&apos;s Story titles, analysis, flashcards and market reads, and help group Articles into
          Stories and rank search results. What they write can be wrong or incomplete, even with a citation. Open the cited
          Article before you rely on a claim.
        </p>
        <p className="record-prose">
          Tessera sends Article text and your search text to outside AI providers to do this. Do not put personal or
          confidential information in a search.
        </p>
      </section>

      <section className="record-section">
        <h2>Nothing here is advice</h2>
        <p className="record-prose">
          Tessera does not give financial, legal, medical or other professional advice. Do not use it to decide about a
          person&apos;s job, education, credit, insurance, housing, health or legal rights.
        </p>
      </section>

      <section className="record-section">
        <h2>What you may not do</h2>
        <ul className="record-prose">
          <li>Break the law or anyone&apos;s rights, including privacy and copyright.</li>
          <li>Deceive, harass, threaten or exploit people, or run fraud, spam or fake campaigns.</li>
          <li>Pass off AI-written text as a person&apos;s work, or as the words of a Publisher it cites.</li>
          <li>Use what Tessera writes to train, fine-tune or distil an AI model.</li>
          <li>Attack Tessera, get around its limits, or copy its content in bulk.</li>
        </ul>
      </section>

      <p className="form-aside">
        Last updated <time dateTime="2026-12-24">24 December 2026</time>. <Link href="/register">Create an account</Link>
      </p>
    </main>
  );
}
