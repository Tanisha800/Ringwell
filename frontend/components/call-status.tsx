import type { Activity, CallState } from "../lib/call";

const ACTIVITY_TEXT: Record<Activity, string> = {
  listening: "Listening. Go ahead and speak.",
  thinking: "Thinking…",
  speaking: "Speaking. You can interrupt.",
};

/** Where the call stands, and what the assistant is doing. */
export function CallStatus({ state }: { state: CallState }) {
  const isConnected = state !== "connecting" && state !== "reconnecting";
  return (
    <>
      {/* Only the connection is read out by screen readers. Reading out every turn would talk
          over the call. */}
      <p role="status" className="mt-2 text-quiet">
        {state === "connecting" && "Connecting. Your browser may ask to use the microphone."}
        {state === "reconnecting" && "The connection dropped. Reconnecting…"}
        {isConnected && "Connected. Your microphone is on."}
      </p>
      {isConnected && (
        <p className="mt-4 flex items-center gap-3 font-semibold">
          <span
            aria-hidden
            className={`size-3 rounded-full border-2 border-accent ${
              state === "listening" ? "" : "bg-accent"
            } ${state === "thinking" ? "motion-safe:animate-pulse" : ""}`}
          />
          {ACTIVITY_TEXT[state]}
        </p>
      )}
    </>
  );
}
