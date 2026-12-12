"use client";
import { useCallback, useEffect, useState } from "react";

/**
 * A string state mirrored in the page URL's query (?name=value), so filtered views
 * survive a reload and can be shared as a link. Empty / default values are removed.
 */
export function useUrlState<T extends string>(name: string, defaultValue: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(defaultValue);

  useEffect(() => {
    const v = new URLSearchParams(window.location.search).get(name);
    if (v !== null) setValue(v as T);
  }, [name]);

  const update = useCallback(
    (v: T) => {
      setValue(v);
      const url = new URL(window.location.href);
      if (v && v !== defaultValue) url.searchParams.set(name, v);
      else url.searchParams.delete(name);
      window.history.replaceState(window.history.state, "", url.toString());
    },
    [name, defaultValue]
  );

  return [value, update];
}
