import type { ReactNode } from "react";
import styles from "./primitives.module.css";

// Ported from frontend/src/components/primitives.tsx (S01-08). Only what a ported page reads is here;
// each page ticket brings the rest of the file across unchanged.
export function RefusedState({ role = "your role", children }: { role?: string; children?: ReactNode }) {
  return <section className={`${styles.state} ${styles.refused}`} role="alert" aria-label={`Restricted to ${role}`}><p className={styles.stateTitle}>This area is restricted to {role}.</p><p className={styles.stateCopy}>{children ?? "You do not have permission to view this content."}</p></section>;
}
