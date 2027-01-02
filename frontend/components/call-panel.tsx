"use client";

import { useEffect, useRef, useState } from "react";

import { type Business, listBusinesses } from "../lib/api";
import { type CallState, startCall } from "../lib/call";
import { type Line, updateLines } from "../lib/transcript";
import { CallStatus } from "./call-status";
import { PrivacyNotice } from "./privacy-notice";
import { Transcript } from "./transcript";

const BUTTON =
  "min-h-12 w-full rounded-md px-5 font-semibold focus-visible:outline-2 " +
  "focus-visible:outline-offset-2 focus-visible:outline-accent sm:w-auto";

export function CallPanel() {
  const [businesses, setBusinesses] = useState<Business[]>();
  const [chosen, setChosen] = useState<Business>();
  // Missing when there is no call.
  const [state, setState] = useState<CallState>();
  const [lines, setLines] = useState<Line[]>([]);
  const [message, setMessage] = useState<{ text: string; isProblem: boolean }>();
  const call = useRef<{ hangUp: () => void }>(undefined);

  useEffect(() => {
    let left = false;
    listBusinesses().then(
      (found) => !left && setBusinesses(found),
      (error: Error) => !left && setMessage({ text: error.message, isProblem: true }),
    );
    return () => {
      left = true;
      call.current?.hangUp();
    };
  }, []);

  function start(business: Business) {
    setMessage(undefined);
    setLines([]);
    setState("connecting");
    call.current = startCall(business.slug, {
      onState: setState,
      onLine: (line) => setLines((earlier) => updateLines(earlier, line)),
      onEnd: (problem) => {
        setState(undefined);
        setMessage({ text: problem ?? "The call has ended.", isProblem: problem !== undefined });
      },
    });
  }

  return (
    <section className="mt-8 rounded-lg border border-line bg-panel p-5 sm:p-7">
      {state === undefined ? (
        <>
          <fieldset>
            <legend className="text-lg font-semibold">Who do you want to call?</legend>
            {!businesses && !message && <p className="mt-3 text-quiet">Loading businesses…</p>}
            {businesses?.length === 0 && (
              <p className="mt-3 text-quiet">No business is taking calls right now.</p>
            )}
            <div className="mt-3 divide-y divide-line">
              {businesses?.map((business) => (
                <label
                  key={business.slug}
                  className="flex min-h-12 cursor-pointer items-center gap-3"
                >
                  <input
                    type="radio"
                    name="business"
                    className="size-5 accent-accent"
                    checked={chosen?.slug === business.slug}
                    onChange={() => setChosen(business)}
                  />
                  {business.name}
                </label>
              ))}
            </div>
          </fieldset>
          {chosen && (
            <div className="mt-6">
              <PrivacyNotice />
              <button
                type="button"
                className={`${BUTTON} mt-5 bg-accent text-on-accent hover:opacity-90`}
                onClick={() => start(chosen)}
              >
                I understand, start the call
              </button>
            </div>
          )}
        </>
      ) : (
        <>
          <h2 className="text-lg font-semibold">{chosen?.name}</h2>
          <CallStatus state={state} />
          <button
            type="button"
            className={`${BUTTON} mt-6 border border-alert text-alert hover:bg-alert/10`}
            onClick={() => call.current?.hangUp()}
          >
            {state === "connecting" ? "Cancel" : "Hang up"}
          </button>
        </>
      )}
      {message && (
        <p
          role={message.isProblem ? "alert" : "status"}
          className={`mt-5 ${message.isProblem ? "text-alert" : "text-quiet"}`}
        >
          {message.text}
        </p>
      )}
      {lines.length > 0 && <Transcript lines={lines} />}
    </section>
  );
}
