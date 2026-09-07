import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { motion } from "motion/react";
import { useMotions, type Motion, type MotionName } from "./motion";

// Chapter 02's check on the motion vocabulary: with prefers-reduced-motion set, a
// component using `enter` renders at its final state immediately — no opacity 0
// left in the inline style for an instant that never resolves for the reader who
// asked for stillness. The un-reduced case cannot be read off a rendered element
// here (jsdom flushes the animation synchronously inside act()), so it is read
// off the variants the hook returns: the same motion, with its starting state.

function Probe() {
  const motions = useMotions();
  return <motion.div {...motions.enter}>Entered</motion.div>;
}

// One mutable MediaQueryList, returned from every matchMedia call: motion caches
// the list object it first reads, so a second stubbed matchMedia would never be
// consulted — the state has to change on the object the cache already holds, and
// the change listeners notified, because useSyncExternalStore re-reads only on
// notification rather than on every render.
const changeListeners = new Set<() => void>();
const reducedMotionQuery = {
  matches: false,
  media: "(prefers-reduced-motion: reduce)",
  addEventListener: (_event: string, listener: () => void) => void changeListeners.add(listener),
  removeEventListener: (_event: string, listener: () => void) => void changeListeners.delete(listener),
  addListener: (listener: () => void) => void changeListeners.add(listener),
  removeListener: (listener: () => void) => void changeListeners.delete(listener),
  onchange: null,
  dispatchEvent: vi.fn(() => false),
};

function setReducedMotion(matches: boolean) {
  const changed = reducedMotionQuery.matches !== matches;
  reducedMotionQuery.matches = matches;
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue(reducedMotionQuery));
  if (changed) for (const listener of changeListeners) listener();
}

describe("the motion vocabulary", () => {
  it("renders an entering component at its final state when the reader prefers reduced motion", () => {
    setReducedMotion(true);
    render(<Probe />);

    expect(screen.getByText("Entered").style.opacity).not.toBe("0");
  });

  it("starts enter from a hidden state when motion is allowed, so the rise is there to animate", () => {
    setReducedMotion(false);
    let motions!: Record<MotionName, Motion>;
    render(<ProbeWith hook={(m) => (motions = m)} />);

    expect(motions.enter.initial).toEqual({ opacity: 0, y: 8 });
    expect(motions.enter.animate).toMatchObject({ opacity: 1, y: 0 });
  });

  it("collapses every motion to its final state under reduced motion", () => {
    setReducedMotion(true);
    let motions!: Record<MotionName, Motion>;
    render(<ProbeWith hook={(m) => (motions = m)} />);

    // `enter` arrives already at the end state; `expand` keeps its heights
    // unset so the content it reveals is never hidden behind a zero; `press`
    // has nothing to animate and so has no state at all.
    expect(motions.enter.initial).toEqual(motions.enter.animate);
    expect(motions.expand.initial).not.toHaveProperty("height");
    expect(motions.press.whileTap).toBeUndefined();
  });
});

// `useMotions` is a hook, so the variants it returns reach a test through a
// component rather than a call — this is that component, for the tests that
// assert the vocabulary itself rather than a rendered page.
function ProbeWith({ hook }: { hook: (motions: Record<MotionName, Motion>) => void }) {
  hook(useMotions());
  return null;
}
