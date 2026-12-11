// A tiny hash router: every page has its own address (e.g. #/experiments/2/dilemma/morebench-001),
// so a view can be bookmarked or shared and the browser's back button works.
import { useEffect, useState } from "react";

export function useRoute(): string[] {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onChange = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
}

export const href = (path: string) => `#${path}`;

export const go = (path: string) => {
  window.location.hash = path;
};
