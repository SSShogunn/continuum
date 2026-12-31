import { useEffect, useState } from "react";

const KEY = "continuum:signed-in-before";

function readFlag(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

function writeFlag() {
  try {
    window.localStorage.setItem(KEY, "1");
  } catch {
    return;
  }
}

export function useRememberSignedIn(signedIn: boolean | undefined) {
  useEffect(() => {
    if (signedIn) writeFlag();
  }, [signedIn]);
}

export function useReturningVisitor(signedIn: boolean | undefined): boolean {
  const [seenBefore] = useState(readFlag);
  useRememberSignedIn(signedIn);
  return seenBefore;
}
