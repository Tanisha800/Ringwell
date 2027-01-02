/** Requests to the Ringwell API. */

// Everything named NEXT_PUBLIC_ is readable by anyone, so never put a key in one.
const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export type Business = { slug: string; name: string };

/** What LiveKit needs to join one call. The names match the API's reply. */
export type CallPass = { server_url: string; participant_token: string };

/** A problem described in words that can be shown to the visitor. */
export class CallProblem extends Error {}

export async function listBusinesses(): Promise<Business[]> {
  return (await request("/businesses")).json();
}

export async function requestCall(slug: string): Promise<CallPass> {
  const response = await request("/calls", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ business: slug }),
  });
  return response.json();
}

async function request(path: string, options?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, options);
  } catch {
    throw new CallProblem("Ringwell cannot be reached right now. Please try again later.");
  }
  if (response.ok) return response;
  // The API writes these two for visitors: no such business, and too many calls.
  if (response.status === 404 || response.status === 429) {
    const { detail } = await response.json();
    throw new CallProblem(detail);
  }
  throw new CallProblem("Something went wrong. Please try again later.");
}
