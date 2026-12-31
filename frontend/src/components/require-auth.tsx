import { useAuth } from "@clerk/react";
import { Navigate, Outlet } from "react-router-dom";
import { useRedirectTarget } from "@/lib/redirect-target";
import { useRememberSignedIn } from "@/lib/returning-visitor";

function AuthLoading() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background">
      <p className="font-mono text-sm text-muted-foreground">Loading…</p>
    </div>
  );
}

export function RequireAuth() {
  const { isLoaded, isSignedIn } = useAuth();
  useRememberSignedIn(isSignedIn);

  if (!isLoaded) return <AuthLoading />;

  if (!isSignedIn) {
    return <Navigate to="/sign-in" replace />;
  }

  return <Outlet />;
}

export function RequireGuest() {
  const { isLoaded, isSignedIn } = useAuth();
  const target = useRedirectTarget();

  if (!isLoaded) return <AuthLoading />;

  if (isSignedIn) {
    return <Navigate to={target} replace />;
  }

  return <Outlet />;
}
