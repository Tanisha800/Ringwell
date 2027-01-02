import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";

import CallPage from "../app/page";
import { ANSWER_LIMIT_MS } from "../lib/call";
import { microphone, openMicrophone, resetLiveKit, room, steps } from "./fake-livekit";

vi.mock("livekit-client", async (importOriginal) =>
  (await import("./fake-livekit")).fakeLiveKit(importOriginal<object>),
);

const START = { name: "I understand, start the call" };
const requests: unknown[] = [];
let answerCall: () => Response;

beforeEach(() => {
  resetLiveKit();
  requests.length = 0;
  answerCall = () =>
    Response.json({ server_url: "wss://live.test", participant_token: "pass" }, { status: 201 });
  vi.stubGlobal("fetch", async (url: string, options?: RequestInit) => {
    if (url.endsWith("/businesses")) {
      return Response.json([
        { slug: "first", name: "First Place" },
        { slug: "second", name: "Second Place" },
      ]);
    }
    steps.push("ask for a call");
    requests.push(JSON.parse(String(options?.body)));
    return answerCall();
  });
});

async function choose(name = "Second Place") {
  const page = render(<CallPage />);
  await userEvent.click(await screen.findByLabelText(name));
  return page;
}

async function startCall() {
  const page = await choose();
  await userEvent.click(screen.getByRole("button", START));
  return page;
}

async function talk() {
  const page = await startCall();
  await waitFor(() => expect(steps).toContain("publish microphone"));
  act(() => room.agentSpeaks());
  return page;
}

test("the notice is shown, and the microphone stays off until the visitor agrees", async () => {
  await choose();

  expect(screen.getByText(/Do not share real details/)).toBeTruthy();
  expect(screen.getByText(/third-party speech service/).textContent).toMatch(/training/);
  expect(screen.getByText(/written down and saved/)).toBeTruthy();
  expect(steps).toEqual([]);

  await userEvent.click(screen.getByRole("button", START));
  await waitFor(() => expect(steps).toContain("open microphone"));
});

test("a call cannot start before a business is chosen", async () => {
  render(<CallPage />);
  await screen.findByLabelText("First Place");

  expect(screen.queryByRole("button", START)).toBeNull();
});

test("the microphone opens before a call is used up, and only the business is sent", async () => {
  await talk();

  expect(steps).toEqual([
    "open microphone",
    "ask for a call",
    "join wss://live.test pass",
    "publish microphone",
  ]);
  expect(requests).toEqual([{ business: "second" }]);
  expect(screen.getByRole("status").textContent).toMatch(/^Connected/);
  expect(document.querySelector("audio")).not.toBeNull();
});

test("hanging up turns the microphone off and leaves the call", async () => {
  await talk();
  await userEvent.click(screen.getByRole("button", { name: "Hang up" }));

  expect(microphone.stop).toHaveBeenCalled();
  expect(room.disconnect).toHaveBeenCalled();
  expect(document.querySelector("audio")).toBeNull();
  expect(screen.getByRole("status").textContent).toBe("The call has ended.");
  expect(screen.getByRole("button", START)).toBeTruthy();
});

test.each(["participantDisconnected", "disconnected"])(
  "the microphone turns off when the agent ends the call (%s)",
  async (event) => {
    await talk();
    act(() => room.emit(event));

    expect(microphone.stop).toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toBe("The call has ended.");
  },
);

test("leaving the page hangs up", async () => {
  const page = await talk();
  page.unmount();

  expect(microphone.stop).toHaveBeenCalled();
  expect(room.disconnect).toHaveBeenCalled();
});

test("cancelling while the browser asks about the microphone uses no call", async () => {
  let allow: (track: typeof microphone) => void = () => {};
  openMicrophone.mockReturnValue(new Promise((resolve) => (allow = resolve)));
  await startCall();
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await act(async () => allow(microphone));

  expect(microphone.stop).toHaveBeenCalled();
  expect(requests).toEqual([]);
});

test.each([
  ["NotAllowedError", /microphone is blocked/],
  ["NotFoundError", /No microphone was found/],
  ["NotReadableError", /Another app is using/],
])("a microphone problem is explained and uses no call (%s)", async (name, message) => {
  openMicrophone.mockRejectedValue(new DOMException("internal words", name));
  await startCall();

  expect((await screen.findByRole("alert")).textContent).toMatch(message);
  expect(requests).toEqual([]);
});

test("a refused call shows the API's reason and turns the microphone off", async () => {
  answerCall = () => Response.json({ detail: "All lines are busy." }, { status: 429 });
  await startCall();

  expect((await screen.findByRole("alert")).textContent).toBe("All lines are busy.");
  expect(microphone.stop).toHaveBeenCalled();
});

test("an unexpected error is not shown in the API's own words", async () => {
  answerCall = () => new Response("internal words", { status: 500 });
  await startCall();

  expect((await screen.findByRole("alert")).textContent).toMatch(/^Something went wrong/);
});

test("the call ends with a message if the agent never answers", async () => {
  await choose();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    screen.getByRole("button", START).click();
    await waitFor(() => expect(steps).toContain("publish microphone"));
    act(() => void vi.advanceTimersByTime(ANSWER_LIMIT_MS));
  } finally {
    vi.useRealTimers();
  }

  expect(screen.getByRole("alert").textContent).toMatch(/^Nobody answered/);
  expect(microphone.stop).toHaveBeenCalled();
});

test("the page says so when the API cannot be reached", async () => {
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("internal words")));
  render(<CallPage />);

  expect((await screen.findByRole("alert")).textContent).toMatch(/cannot be reached/);
});

function transcript() {
  return [...screen.getByRole("log").children].map((line) =>
    [...line.children].map((part) => part.textContent).join(": "),
  );
}

test("the transcript grows as the assistant speaks", async () => {
  await talk();
  let finish = () => {};
  const waiting = new Promise<void>((resolve) => (finish = resolve));
  async function* speech() {
    yield "Hello. ";
    await waiting;
    yield "How can I help?";
  }
  let reading: Promise<void>;
  await act(async () => void (reading = room.write("agent-1", "a", speech())));
  expect(transcript()).toEqual(["Assistant: Hello. "]);

  finish();
  await act(() => reading);
  expect(transcript()).toEqual(["Assistant: Hello. How can I help?"]);
});

test("corrections replace the caller's line and keep its place", async () => {
  await talk();
  await act(() => room.write("caller", "b", ["Book a hair"]));
  await act(() => room.write("agent-1", "c", ["Sure."]));
  await act(() => room.write("caller", "b", ["Book a haircut."]));

  expect(transcript()).toEqual(["You: Book a haircut.", "Assistant: Sure."]);
});

test("an old correction that arrives late does not replace a newer one", async () => {
  await talk();
  let finish = () => {};
  const waiting = new Promise<void>((resolve) => (finish = resolve));
  async function* slow() {
    await waiting;
    yield "Monday at two";
  }
  const reading = room.write("caller", "b", slow());
  await act(() => room.write("caller", "b", ["Monday at ten"]));
  finish();
  await act(() => reading);

  expect(transcript()).toEqual(["You: Monday at ten"]);
});

test("what people say is shown as plain text", async () => {
  await talk();
  await act(() => room.write("caller", "b", ["<img src=x onerror=alert(1)>"]));

  expect(transcript()).toEqual(["You: <img src=x onerror=alert(1)>"]);
  expect(document.querySelector("img")).toBeNull();
});

test("the transcript stays after the call, and the next call starts a new one", async () => {
  await talk();
  await act(() => room.write("agent-1", "a", ["Goodbye."]));
  await userEvent.click(screen.getByRole("button", { name: "Hang up" }));
  expect(transcript()).toEqual(["Assistant: Goodbye."]);

  await userEvent.click(screen.getByRole("button", START));
  expect(screen.queryByRole("log")).toBeNull();
});

test("the page shows what the assistant is doing, but only once it can be heard", async () => {
  await startCall();
  await waitFor(() => expect(steps).toContain("publish microphone"));
  act(() => room.agentIs("speaking"));
  expect(screen.getByRole("status").textContent).toMatch(/^Connecting/);

  act(() => room.agentSpeaks());
  expect(screen.getByText(/^Speaking/)).toBeTruthy();
  act(() => room.agentIs("listening"));
  expect(screen.getByText(/^Listening/)).toBeTruthy();
  act(() => room.agentIs("thinking"));
  expect(screen.getByText(/^Thinking/)).toBeTruthy();
  act(() => room.agentIs("idle"));
  expect(screen.getByText(/^Thinking/)).toBeTruthy();
});

test("a dropped connection is shown until it returns", async () => {
  await talk();
  act(() => room.agentIs("speaking"));
  act(() => room.emit("reconnecting"));
  expect(screen.getByRole("status").textContent).toMatch(/Reconnecting/);
  expect(screen.queryByText(/^Speaking/)).toBeNull();

  act(() => room.emit("reconnected"));
  expect(screen.getByRole("status").textContent).toMatch(/^Connected/);
  expect(screen.getByText(/^Speaking/)).toBeTruthy();
});
