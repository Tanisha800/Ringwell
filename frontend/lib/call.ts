/** One voice call, from opening the microphone to hanging up. */

import {
  createLocalAudioTrack,
  type LocalAudioTrack,
  MediaDeviceFailure,
  Room,
  RoomEvent,
  Track,
} from "livekit-client";

import { CallProblem, requestCall } from "./api";

// How long to wait for the agent. Without this, a visitor would wait in silence.
export const ANSWER_LIMIT_MS = 20_000;

export type CallEvents = {
  /** The agent is in the call and can be heard. */
  onAnswer: () => void;
  /** Called once, however the call ends. The problem is missing after a normal ending. */
  onEnd: (problem?: string) => void;
};

/** Start a call. This turns the microphone on, so only use it after the visitor agrees. */
export function startCall(slug: string, { onAnswer, onEnd }: CallEvents): { hangUp: () => void } {
  const room = new Room();
  const speakers: HTMLMediaElement[] = [];
  let microphone: LocalAudioTrack | undefined;
  let answerTimer: ReturnType<typeof setTimeout> | undefined;
  let ended = false;

  function end(problem?: string) {
    if (ended) return;
    ended = true;
    clearTimeout(answerTimer);
    microphone?.stop();
    speakers.forEach((speaker) => speaker.remove());
    void room.disconnect();
    onEnd(problem);
  }

  room.on(RoomEvent.TrackSubscribed, (track) => {
    if (ended || track.kind !== Track.Kind.Audio) return;
    clearTimeout(answerTimer);
    const speaker = track.attach();
    speakers.push(speaker);
    document.body.append(speaker);
    onAnswer();
  });
  // Only the agent can be in the room with the visitor.
  room.on(RoomEvent.ParticipantDisconnected, () => end());
  room.on(RoomEvent.Disconnected, () => end());

  async function connect() {
    // First, so that refusing the microphone does not use up one of the limited calls.
    microphone = await openMicrophone();
    if (ended) return microphone.stop();
    const pass = await requestCall(slug);
    if (ended) return;
    await room.connect(pass.server_url, pass.participant_token);
    if (ended) return void room.disconnect();
    answerTimer = setTimeout(
      () => end("Nobody answered. Please try again later."),
      ANSWER_LIMIT_MS,
    );
    await room.localParticipant.publishTrack(microphone);
  }

  connect().catch((error: unknown) =>
    end(
      error instanceof CallProblem
        ? error.message
        : "The call could not connect. Check your internet connection and try again.",
    ),
  );

  return { hangUp: () => end() };
}

async function openMicrophone(): Promise<LocalAudioTrack> {
  try {
    return await createLocalAudioTrack();
  } catch (error) {
    switch (MediaDeviceFailure.getFailure(error)) {
      case MediaDeviceFailure.PermissionDenied:
        throw new CallProblem(
          "The microphone is blocked. Allow it for this page in your browser, then try again.",
        );
      case MediaDeviceFailure.NotFound:
        throw new CallProblem("No microphone was found. Connect one, then try again.");
      case MediaDeviceFailure.DeviceInUse:
        throw new CallProblem(
          "Another app is using the microphone. Close that app, then try again.",
        );
      default:
        throw new CallProblem("The microphone could not be turned on. Please try again.");
    }
  }
}
