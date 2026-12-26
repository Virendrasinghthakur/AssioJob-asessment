import { useState } from "react";

/** A true/false choice that survives a reload, for example "this panel is collapsed". */
export function useStoredFlag(name: string, initial: boolean): [boolean, () => void] {
  const [value, setValue] = useState(() => {
    try {
      const stored = localStorage.getItem(name);
      return stored === null ? initial : stored === "true";
    } catch {
      return initial; // storage is blocked in this browser
    }
  });
  const toggle = () => {
    setValue(!value);
    try {
      localStorage.setItem(name, String(!value));
    } catch {
      /* the choice still works until the page is reloaded */
    }
  };
  return [value, toggle];
}
