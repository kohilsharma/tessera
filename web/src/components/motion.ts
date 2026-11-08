"use client";

import { useReducedMotion } from "motion/react";
import type { HTMLMotionProps } from "motion/react";

// The six named motions (DESIGN.md §7), defined once here so a call site cannot
// invent a seventh. `useMotions()` is the only door to them, and it is where
// prefers-reduced-motion is wired: under it every motion collapses to its final
// state — `initial` equals `animate`, durations are zero — so nothing moves at
// all, rather than everything moving slightly faster. One wiring, in the module,
// because a per-call-site guard is one a call site forgets.
//
// Each motion is a set of motion-component props (`initial`, `animate`, `exit`,
// `transition`, `whileTap`, `layout`) rather than a `Variants` tree: the six are
// combined at the call site (a route takes `enter`'s arrival and `exit`'s
// departure on one element), and per-phase transitions live inside the phase
// they time so combining two motions cannot overwrite one duration with the
// other's.

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];

export type Motion = Pick<
  HTMLMotionProps<"div">,
  "initial" | "animate" | "exit" | "transition" | "whileTap" | "layout"
>;

export const MOTION_NAMES = ["enter", "exit", "reorder", "expand", "press", "count"] as const;
export type MotionName = (typeof MOTION_NAMES)[number];

const FULL: Record<MotionName, Motion> = {
  // A row, card or panel arriving: fade and an 8px rise.
  enter: {
    initial: { opacity: 0, y: 8 },
    animate: { opacity: 1, y: 0, transition: { duration: 0.32, ease: EASE } },
  },
  // Something being removed: fade and a 4px fall, quicker than the arrival
  // because a departure is read in passing and an arrival is read.
  exit: {
    exit: { opacity: 0, y: 4, transition: { duration: 0.18, ease: EASE } },
  },
  // A list re-sorting or filtering: the layout animation, so a row can be
  // followed to where it lands. Spread onto an element that also has
  // `layout`'s boolean — this sets it.
  reorder: {
    layout: true,
    transition: { duration: 0.32, ease: EASE },
  },
  // A disclosure, lane, or rail section opening: height and opacity together,
  // since a height change alone reads as a jump and an opacity change alone
  // leaves the gap visible before it closes.
  expand: {
    initial: { height: 0, opacity: 0 },
    animate: { height: "auto", opacity: 1, transition: { duration: 0.24, ease: EASE } },
    exit: { height: 0, opacity: 0, transition: { duration: 0.24, ease: EASE } },
  },
  // Buttons, chips, entries: scale 0.98 under the pointer, released on lift.
  press: {
    whileTap: { scale: 0.98, transition: { duration: 0.09, ease: EASE } },
  },
  // A number changing in a ledger or dashboard: tween the value, linear, no
  // easing drama — the change is the information, not the flourish.
  count: {
    transition: { duration: 0.6, ease: "linear" },
  },
};

// The same six, collapsed: every state is the final state. `expand` drops its
// heights rather than zeroing them, because an initial height of 0 would hide
// the content this motion exists to reveal.
const REDUCED: Record<MotionName, Motion> = {
  enter: { initial: { opacity: 1, y: 0 }, animate: { opacity: 1, y: 0 } },
  exit: { exit: { opacity: 1, transition: { duration: 0 } } },
  reorder: { layout: false, transition: { duration: 0 } },
  expand: { initial: { opacity: 1 }, animate: { opacity: 1 } },
  press: {},
  count: { transition: { duration: 0 } },
};

export function useMotions(): Record<MotionName, Motion> {
  return useReducedMotion() ? REDUCED : FULL;
}
