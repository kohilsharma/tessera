import Link from "next/link";

export default function Wordmark({ to }: { to: string }) {
  return (
    <Link className="site-wordmark" href={to} aria-label="Tessera home">
      <span className="site-mark" aria-hidden="true">
        <i />
        <i />
      </span>
      TESSERA
    </Link>
  );
}
