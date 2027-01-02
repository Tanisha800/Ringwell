/** What was said, as it is said. LiveKit sends it to the room as streams of text. */

import type { Room } from "livekit-client";

export type Line = { id: string; speaker: "assistant" | "caller"; text: string };

/** Report each line every time it grows or changes. Call this before joining the room. */
export function followTranscript(room: Room, onLine: (line: Line) => void) {
  const newest = new Map<string, string>();

  room.registerTextStreamHandler("lk.transcription", async (stream, { identity }) => {
    // The assistant's line is one stream that grows as it speaks. The caller's line is sent
    // again in full, as a new stream, each time the speech service corrects itself.
    const id = stream.info.attributes?.["lk.segment_id"] ?? stream.info.id;
    newest.set(id, stream.info.id);
    const speaker = identity === room.localParticipant.identity ? "caller" : "assistant";
    let text = "";
    try {
      for await (const piece of stream) {
        // A later correction has replaced this one.
        if (newest.get(id) !== stream.info.id) return;
        text += piece;
        if (text.trim()) onLine({ id, speaker, text });
      }
    } catch {
      // The call ended in the middle of a line. What was already shown is still right.
    }
  });
}

/** Add a new line, or replace an earlier version of the same one without moving it. */
export function updateLines(lines: Line[], line: Line): Line[] {
  return lines.some(({ id }) => id === line.id)
    ? lines.map((item) => (item.id === line.id ? line : item))
    : [...lines, line];
}
