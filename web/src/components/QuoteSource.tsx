import type { MarketPanel } from "@/api/client";
import styles from "./primitives.module.css";

// ADR-0036: a price names who produced it. A Mock price is invented, and "mock" is our word for it, not a reader's.
// Equibles' terms ask for this link beside the prices, and that search engines may count it: no `nofollow`.
export function QuoteSource({ source }: { source: MarketPanel["quote"]["source"] }) {
  if (source === "mock") return <>Simulated, not a market price</>;
  if (source === "equibles") return <a className={styles.quoteSource} href="https://equibles.com" target="_blank" rel="noreferrer">Equibles</a>;
  return <>{source}</>;
}
