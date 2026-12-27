import { useEffect } from "react";

/** The browser tab's title. index.html carries a neutral one, because customers open the same site. */
export function usePageTitle(title: string) {
  useEffect(() => {
    document.title = title;
  }, [title]);
}
