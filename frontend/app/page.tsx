import { CallPanel } from "../components/call-panel";

export default function CallPage() {
  return (
    <main className="mx-auto max-w-xl px-5 py-10 sm:py-16">
      <h1 className="text-3xl font-semibold tracking-tight text-balance">
        Talk to an AI receptionist
      </h1>
      <p className="mt-3 text-quiet">
        Book, move or cancel an appointment by voice. The businesses are made up, so nothing you
        book is real.
      </p>
      <CallPanel />
    </main>
  );
}
