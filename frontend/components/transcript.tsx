"use client";

import { useEffect, useRef } from "react";

import type { Line } from "../lib/transcript";

const NAMES = { assistant: "Assistant", caller: "You" };

/** What was said. It follows the newest line, unless the visitor has scrolled up to read. */
export function Transcript({ lines }: { lines: Line[] }) {
  const box = useRef<HTMLDivElement>(null);
  const isFollowing = useRef(true);

  useEffect(() => {
    if (box.current && isFollowing.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines]);

  return (
    <div className="mt-7 border-t border-line pt-5">
      <h2 id="transcript-title" className="font-semibold">
        Transcript
      </h2>
      <p className="mt-1 text-sm text-quiet">Written by a computer, so it may have mistakes.</p>
      <div
        ref={box}
        // A screen reader would otherwise read each line aloud over the call.
        role="log"
        aria-live="off"
        aria-labelledby="transcript-title"
        tabIndex={0}
        className="mt-3 max-h-80 space-y-4 overflow-y-auto focus-visible:outline-2 focus-visible:outline-accent"
        onScroll={({ currentTarget: { scrollHeight, scrollTop, clientHeight } }) => {
          isFollowing.current = scrollHeight - scrollTop - clientHeight < 40;
        }}
      >
        {lines.map(({ id, speaker, text }) => (
          <div key={id}>
            <p className={`text-sm font-semibold ${speaker === "caller" ? "text-accent" : "text-quiet"}`}>
              {NAMES[speaker]}
            </p>
            <p className="wrap-anywhere">{text}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
