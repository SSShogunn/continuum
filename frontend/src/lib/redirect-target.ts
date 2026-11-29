import { useSearchParams } from "react-router-dom";

const DEFAULT_TARGET = "/dashboard";

function sameOriginPath(value: string | null): string {
  if (!value) return DEFAULT_TARGET;
  try {
    const url = new URL(value, window.location.origin);
    if (url.origin !== window.location.origin) return DEFAULT_TARGET;
    return `${url.pathname.replace(/^\/+/, "/")}${url.search}${url.hash}`;
  } catch {
    return DEFAULT_TARGET;
  }
}

export function useRedirectTarget() {
  const [params] = useSearchParams();
  return sameOriginPath(params.get("redirect_url"));
}
