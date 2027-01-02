/** Stands in for LiveKit's browser library, so tests need no microphone or network. */

import { vi } from "vitest";

type Listener = (...values: unknown[]) => void;

/** What happened, in order. */
export const steps: string[] = [];
export const microphone = { stop: vi.fn() };
export const openMicrophone = vi.fn();
export let room: FakeRoom;
let streams = 0;

type FakeStream = AsyncIterable<string> & {
  info: { id: string; attributes: Record<string, string> };
};

export class FakeRoom {
  private listeners = new Map<string, Listener>();
  private readText?: (stream: FakeStream, from: { identity: string }) => Promise<void>;
  localParticipant = {
    identity: "caller",
    publishTrack: vi.fn(async () => void steps.push("publish microphone")),
  };
  connect = vi.fn(async (url: string, token: string) => void steps.push(`join ${url} ${token}`));
  disconnect = vi.fn(async () => this.emit("disconnected"));

  constructor() {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    room = this;
  }

  on(event: string, listener: Listener) {
    this.listeners.set(event, listener);
  }

  emit(event: string, ...values: unknown[]) {
    this.listeners.get(event)?.(...values);
  }

  registerTextStreamHandler(topic: string, handler: NonNullable<typeof this.readText>) {
    if (topic === "lk.transcription") this.readText = handler;
  }

  /** Send one stream of text. The returned promise ends when the page has read it all. */
  write(identity: string, segment: string, pieces: Iterable<string> | AsyncIterable<string>) {
    const info = { id: `stream-${++streams}`, attributes: { "lk.segment_id": segment } };
    async function* read() {
      yield* pieces;
    }
    return this.readText!(Object.assign(read(), { info }), { identity });
  }

  agentIs(state: string) {
    this.emit("participantAttributesChanged", { "lk.agent.state": state });
  }

  agentSpeaks() {
    this.emit("trackSubscribed", { kind: "audio", attach: () => document.createElement("audio") });
  }
}

export function resetLiveKit() {
  steps.length = 0;
  microphone.stop.mockReset();
  openMicrophone.mockReset().mockImplementation(async () => {
    steps.push("open microphone");
    return microphone;
  });
}

/** Everything else in the library stays real, such as event names and error types. */
export async function fakeLiveKit(importOriginal: () => Promise<object>) {
  return { ...(await importOriginal()), Room: FakeRoom, createLocalAudioTrack: openMicrophone };
}
