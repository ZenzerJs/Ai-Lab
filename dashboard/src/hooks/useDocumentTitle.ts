import { useEffect } from "react";
import { Destination, formatDocumentTitle } from "../lib/workspace";

export { formatDocumentTitle };

export function useDocumentTitle(
  destination?: Destination | string,
  context?: string | null,
): string {
  const title = formatDocumentTitle(destination, context);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.title = title;
    }
  }, [title]);

  return title;
}
