/** Shown before the microphone starts. Visitors agree to it by starting the call. */
export function PrivacyNotice() {
  return (
    <div className="border-l-4 border-accent pl-4">
      <h2 className="font-semibold">Before your microphone turns on</h2>
      <ul className="mt-2 list-disc space-y-1.5 pl-5">
        <li>
          <strong>Do not share real details.</strong> Make up a name, phone number and address.
        </li>
        <li>You will talk to an AI assistant, not a person.</li>
        <li>
          Your voice goes to a third-party speech service, and your words to a third-party AI
          service. Both may use them for training.
        </li>
        <li>The call is written down and saved.</li>
      </ul>
    </div>
  );
}
