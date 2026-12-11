import { MODE_LABEL, useSessionMode } from "../lib/SessionModeContext";
import type { TimingMode } from "../api/types";

const MODES: TimingMode[] = ["poc", "baseline"];

/** Chooses how an SME session is timed. The choice is kept for the browser session. */
export function ModeSwitch() {
  const { mode, setMode } = useSessionMode();
  return (
    <fieldset className="mode-switch">
      <legend>Session mode</legend>
      {MODES.map((value) => (
        <label key={value} className={`mode-switch__option${mode === value ? " is-selected" : ""}`}>
          <input
            type="radio"
            name="session-mode"
            value={value}
            checked={mode === value}
            onChange={() => setMode(value)}
          />
          <span>{MODE_LABEL[value]}</span>
        </label>
      ))}
    </fieldset>
  );
}
