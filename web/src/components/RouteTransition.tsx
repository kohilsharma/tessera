"use client";

import { Component, createRef, type ReactNode } from "react";
import { animate, motion, type TargetAndTransition } from "motion/react";
import type { Motion } from "./motion";

type Props = { pathname: string; enter: Motion; exit: Motion; children: ReactNode };

// Next unmounts the old route itself. Capture its DOM before that mutation, without retaining
// router internals or delaying the next page's queries. The departing copy cannot receive input.
// shortcut: DOM snapshots omit canvas pixels; copy them when a canvas-backed route is ported.
export default class RouteTransition extends Component<Props> {
  private ground = createRef<HTMLDivElement>();
  private departures = new Map<HTMLElement, ReturnType<typeof animate>>();

  getSnapshotBeforeUpdate(previous: Props): HTMLElement | null {
    if (previous.pathname === this.props.pathname) return null;
    const page = this.ground.current?.firstElementChild as HTMLElement | undefined;
    if (!page) return null;
    const copy = page.cloneNode(true) as HTMLElement;
    copy.inert = true;
    copy.setAttribute("inert", "");
    copy.setAttribute("aria-hidden", "true");
    copy.querySelectorAll("[id]").forEach((node) => node.removeAttribute("id"));
    copy.querySelectorAll('input[type="password"]').forEach((node) => {
      (node as HTMLInputElement).value = "";
      node.removeAttribute("value");
    });
    Object.assign(copy.style, { position: "absolute", top: "0", left: "0", width: `${page.offsetWidth}px`, pointerEvents: "none" });
    return copy;
  }

  componentDidUpdate(_previous: Props, _state: unknown, copy: HTMLElement | null) {
    if (!copy) return;
    const { transition, ...target } = this.props.exit.exit as TargetAndTransition;
    if (transition?.duration === 0) return;
    this.ground.current?.append(copy);
    const animation = animate(copy, target, transition);
    this.departures.set(copy, animation);
    void animation.then(() => {
      copy.remove();
      this.departures.delete(copy);
    });
  }

  componentWillUnmount() {
    for (const [copy, animation] of this.departures) {
      animation.stop();
      copy.remove();
    }
  }

  render() {
    return (
      <div className="page-ground" ref={this.ground}>
        <motion.div key={this.props.pathname} {...this.props.enter} style={{ display: "flow-root" }}>
          {this.props.children}
        </motion.div>
      </div>
    );
  }
}
