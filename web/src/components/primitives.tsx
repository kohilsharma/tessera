import React, { type ComponentPropsWithoutRef, type ReactNode } from "react";
import { Select } from "@base-ui-components/react";
import { Popover } from "@base-ui-components/react/popover";
import { LockKey } from "@phosphor-icons/react";
import { Bar, BarChart, ResponsiveContainer, XAxis, YAxis } from "recharts";
import { PUBLISHER_LEANINGS, type CoverageSpectrum, type LeaningRating, type LeaningSource } from "@/api/client";
import styles from "./primitives.module.css";
import evidenceStyles from "./analysisRegister.module.css";

// Ported from frontend/src/components/primitives.tsx (S01-08). Only what a ported page reads is here;
// each page ticket brings the rest of the file across unchanged (S01-09: Leaning and CoverageSpectrum).
// SelectField (S01-17, BriefForm) comes first in the file here; the rest follows it.
export function SelectField({ label, children, ...props }: ComponentPropsWithoutRef<"select"> & { label: string }) {
  const { value, defaultValue, onChange, name, required, disabled, id } = props;
  const items = React.Children.toArray(children).flatMap((child) => {
    if (!React.isValidElement(child) || child.type !== "option") return [];
    const option = child as React.ReactElement<{ value?: string; children?: ReactNode }>;
    return [{ value: String(option.props.value), label: option.props.children }];
  });
  return <label className={styles.field}><span>{label}</span><Select.Root items={items} value={value as string | undefined} defaultValue={defaultValue as string | undefined} name={name} required={required} disabled={disabled} id={id} onValueChange={(next) => onChange?.({ target: { value: next ?? "" } } as React.ChangeEvent<HTMLSelectElement>)}><Select.Trigger className={styles.select}><Select.Value /></Select.Trigger><Select.Portal><Select.Positioner><Select.Popup className={styles.selectPopup}><Select.List>{items.map((item) => <Select.Item key={item.value} value={item.value} className={styles.selectItem}>{item.label}</Select.Item>)}</Select.List></Select.Popup></Select.Positioner></Select.Portal></Select.Root></label>;
}

export function RolePanel({ role, children }: { role: string; children: ReactNode }) {
  return <section className={styles.rolePanel} aria-label={`${role} panel`}><p className={styles.rolePanelLabel}><LockKey aria-hidden="true" size={16} /> {role}</p>{children}</section>;
}

export function RefusedState({ role = "your role", children }: { role?: string; children?: ReactNode }) {
  return <section className={`${styles.state} ${styles.refused}`} role="alert" aria-label={`Restricted to ${role}`}><p className={styles.stateTitle}>This area is restricted to {role}.</p><p className={styles.stateCopy}>{children ?? "You do not have permission to view this content."}</p></section>;
}

// CONTEXT.md "Publisher Leaning" · DESIGN.md §8. A rating is somebody else's
// published judgement, so the mark is a *position on their five-point scale*
// rather than a coloured badge: the filled notch says where the outlet sits,
// the label says it in their words, and the colour only reinforces the side
// (§2 rule 3 — remove all colour and the reading survives). The rater's name is
// inside the component, not beside it, so there is no arrangement of these parts
// that shows a verdict about a real publisher with nobody's name on it.
export function Leaning({ leaning, credit = false }: { leaning: LeaningRating | null; credit?: boolean }) {
  // Not a blank: raters cover nationally prominent outlets, so most publishers
  // carry no rating and the honest answer is words, not an empty cell. It names
  // no rater, because there is no rating here and therefore nobody whose
  // judgement this is — which is also what keeps the rater's name out of the
  // component and in the data (ADR-0035).
  if (!leaning) return <span className={styles.leaningUnrated}>No published rating</span>;
  return (
    <span className={styles.leaning}>
      <span className={styles.leaningScale} data-band={leaning.band} aria-hidden="true">
        {PUBLISHER_LEANINGS.map((step) => (
          <span key={step} data-on={step === leaning.rating ? "" : undefined} />
        ))}
      </span>
      <span className={styles.leaningLabel}>{leaning.label}</span>
      {credit ? (
        <Popover.Root>
          <Popover.Trigger nativeButton={false} render={<a />} className={styles.leaningSource} aria-label={`${leaning.source.name} media bias ratings`}>
            {leaning.source.name}
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Positioner sideOffset={8} className={evidenceStyles.positioner}>
              <Popover.Popup className={evidenceStyles.popup}>
                <Popover.Title>Publisher Leaning source</Popover.Title>
                <LeaningAttribution sources={[leaning.source]} />
                <Popover.Close>Close source credit</Popover.Close>
              </Popover.Popup>
            </Popover.Positioner>
          </Popover.Portal>
        </Popover.Root>
      ) : <a
        className={styles.leaningSource}
        href={leaning.source.url}
        target="_blank"
        rel="noreferrer"
        aria-label={`${leaning.source.name} media bias ratings`}
      >
        {leaning.source.name}
      </a>}
    </span>
  );
}

// The credit the rating's licence asks for, once per surface that shows ratings
// (or per rating, inside the mark's popover, with `credit`; ADR-0035):
// the rater's own attribution line and the licence it is published under, both
// openable. Deduplicated here rather than at each call site, so a page hands over
// every rating it drew and gets one line per distinct rater back — including none
// at all when it drew no rating, which is why an unrated page states no licence.
export function LeaningAttribution({ sources }: { sources: LeaningSource[] }) {
  const distinct = [...new Map(sources.map((source) => [source.name, source])).values()];
  if (distinct.length === 0) return null;
  return (
    <p className={styles.leaningAttribution}>
      {distinct.map((source) => (
        <span key={source.name}>
          <a href={source.url} target="_blank" rel="noreferrer">
            {source.attribution}
          </a>{" "}
          Licensed under{" "}
          <a href={source.licenceUrl} target="_blank" rel="noreferrer">
            {source.licence}
          </a>
          .
        </span>
      ))}
    </p>
  );
}

export function CoverageSpectrum({ spectrum }: { spectrum: CoverageSpectrum }) {
  const ratedTotal = spectrum.left + spectrum.centre + spectrum.right;
  if (spectrum.total === 0 || ratedTotal === 0) {
    return <span className={styles.coverageUnrated}>No rated coverage yet ({spectrum.total} Articles)</span>;
  }
  const bands = [
    ["left", "Left", spectrum.left],
    ["centre", "Centre", spectrum.centre],
    ["right", "Right", spectrum.right],
  ] as const;
  return (
    <div className={styles.coverage}>
      <div className={styles.coverageBar} role="img" aria-label={`Coverage spectrum: ${bands.map(([, label, count]) => `${count} ${label.toLowerCase()}`).join(", ")}; ${spectrum.unrated} unrated`}>
        <ResponsiveContainer width="100%" height={28}>
          <BarChart data={[{ name: "Coverage", left: spectrum.left, centre: spectrum.centre, right: spectrum.right }]} layout="vertical" margin={{ top: 0, right: 0, bottom: 0, left: 0 }}>
            <XAxis type="number" domain={[0, spectrum.total]} hide />
            <YAxis type="category" dataKey="name" hide />
            <Bar dataKey="left" stackId="coverage" fill="var(--left)" isAnimationActive={false} />
            <Bar dataKey="centre" stackId="coverage" fill="var(--centre)" isAnimationActive={false} />
            <Bar dataKey="right" stackId="coverage" fill="var(--right)" isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className={styles.coverageLabels}>
        {bands.map(([, label, count]) => <span key={label}>{label} <strong>{count}</strong></span>)}
        {spectrum.unrated > 0 && <span>Unrated <strong>{spectrum.unrated}</strong></span>}
      </div>
      {spectrum.blindspot && <p className={styles.blindspot} role="alert">Blindspot: overwhelmingly {spectrum.blindspot}-leaning coverage among rated Articles.</p>}
      {spectrum.unrated > 0 && <p className={styles.coverageNote}>{spectrum.unrated} Article{spectrum.unrated === 1 ? " has" : "s have"} no published leaning.</p>}
    </div>
  );
}

// The credit the spectrum's ratings travel with, lifted out of CoverageSpectrum
// so it prints once per page rather than once per row — an index that says it on
// every row says it twenty times to a reader who needed to read it once (chapter
// 04 item 7). Stated in full even where a page's spectra are all-unrated: the
// filter that narrows on leaning is on the same page, and the empty state is the
// rater's absence rather than the licence's.
export function CoverageAttribution() {
  return (
    <p className={styles.coverageAttribution}>
      Leanings reproduced from{" "}
      <a href="https://www.allsides.com/media-bias/media-bias-ratings" target="_blank" rel="noreferrer">
        AllSides Media Bias Ratings™
      </a>{" "}
      under{" "}
      <a href="https://creativecommons.org/licenses/by-nc/4.0/" target="_blank" rel="noreferrer">
        CC BY-NC 4.0
      </a>.
    </p>
  );
}
