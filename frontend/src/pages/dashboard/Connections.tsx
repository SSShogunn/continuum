import { useEffect, useState } from "react";
import { useApiClient } from "@/lib/api-client";
import { useOnboarding } from "@/lib/onboarding-context";
import { maskSecret } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Page, Section } from "@/components/page";
import { ErrorState } from "@/components/states";
import { Skeleton } from "@/components/ui/skeleton";
import { Plug } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface Connection {
  client_id: string;
  name: string | null;
  granted_at: string;
  last_used_at: string | null;
  token_count: number;
}

const MCP_URL = import.meta.env.VITE_CONTINUUM_MCP_URL || "https://continuum-mcp.sshogunn.org";
const PLUGIN_COMMANDS = [
  "/plugin marketplace add SSShogunn/continuum",
  "/plugin install continuum@continuum",
];

function CopyRow({ value, display = value }: { value: string; display?: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(value);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  return (
    <div className="flex items-center gap-2">
      <code className="flex-1 text-xs break-all bg-muted rounded p-3 font-mono">{display}</code>
      <Button onClick={copy} variant="outline" size="sm">
        {copied ? "Copied!" : "Copy"}
      </Button>
    </div>
  );
}

interface GettingStartedProps {
  newToken: string | null;
  minting: boolean;
  mintError: string | null;
  onMint: () => void;
}

function GettingStarted({ newToken, minting, mintError, onMint }: GettingStartedProps) {
  return (
    <Section title="Getting started">
      <div className="space-y-3">
        <Card>
          <CardContent className="space-y-4">
            <p className="font-medium text-sm">Claude Code</p>
            <div className="space-y-2">
              <p className="text-muted-foreground text-xs">1. Create a token for the plugin.</p>
              {newToken ? (
                <>
                  <CopyRow value={newToken} display={maskSecret(newToken)} />
                  <p className="text-muted-foreground text-xs">
                    Copy it now — it won&apos;t be shown again after you leave this page. It
                    expires after one year.
                  </p>
                </>
              ) : (
                <Button onClick={onMint} disabled={minting} size="sm">
                  {minting ? "Creating…" : "Create token"}
                </Button>
              )}
              {mintError && <p className="text-destructive text-xs font-mono">{mintError}</p>}
            </div>
            <div className="space-y-2">
              <p className="text-muted-foreground text-xs">
                2. Run these in Claude Code, and paste the token when asked. Requires Node 18 or
                newer.
              </p>
              {PLUGIN_COMMANDS.map((command) => (
                <CopyRow key={command} value={command} />
              ))}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-1">
            <p className="font-medium text-sm">Claude.ai</p>
            <p className="text-muted-foreground text-xs">
              Settings → Connectors → Add custom connector → paste{" "}
              <code className="text-foreground">{MCP_URL}/mcp</code>
            </p>
          </CardContent>
        </Card>
      </div>
    </Section>
  );
}

interface ManualToken {
  id: string;
  label: string;
  createdAt: string;
  revokedAt: string | null;
  lastUsedAt: string | null;
}

function clientLabel(conn: Connection) {
  return conn.name || `Client ${conn.client_id.slice(0, 8)}`;
}

export default function ConnectionsPage() {
  const api = useApiClient();
  const { refresh: refreshOnboarding } = useOnboarding();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [manualTokens, setManualTokens] = useState<ManualToken[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingDisconnect, setPendingDisconnect] = useState<Connection | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [pendingRevoke, setPendingRevoke] = useState<ManualToken | null>(null);
  const [revoking, setRevoking] = useState(false);

  const [hookEnabled, setHookEnabled] = useState<boolean | null>(null);
  const [hookToggling, setHookToggling] = useState(false);
  const [newToken, setNewToken] = useState<string | null>(null);
  const [minting, setMinting] = useState(false);
  const [mintError, setMintError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<{ connections: Connection[]; manual_tokens: ManualToken[] }>("/api/connections")
      .then((data) => {
        setConnections(data.connections ?? []);
        setManualTokens(data.manual_tokens ?? []);
        setLoading(false);
      })
      .catch((e) => {
        setError(String(e));
        setLoading(false);
      });
    api
      .get<{ hook_context_enabled: boolean }>("/api/account/hook-settings")
      .then((data) => setHookEnabled(data.hook_context_enabled));
  }, [api]);

  async function confirmDisconnect() {
    if (!pendingDisconnect) return;
    setDisconnecting(true);
    try {
      await api.delete(`/api/connections/${encodeURIComponent(pendingDisconnect.client_id)}`);
      setConnections((prev) => prev.filter((c) => c.client_id !== pendingDisconnect.client_id));
      refreshOnboarding();
    } catch {
      // no-op — connection stays in the list if the disconnect failed
    } finally {
      setDisconnecting(false);
      setPendingDisconnect(null);
    }
  }

  async function toggleHookEnabled(next: boolean) {
    setHookToggling(true);
    const prev = hookEnabled;
    setHookEnabled(next);
    try {
      await api.post("/api/account/hook-settings", { hook_context_enabled: next });
    } catch {
      setHookEnabled(prev);
    } finally {
      setHookToggling(false);
    }
  }

  async function mintToken() {
    setMinting(true);
    setMintError(null);
    try {
      const data = await api.post<{ token: string; id: string; label: string; createdAt: string }>(
        "/api/tokens",
        { label: `Plugin token · ${new Date().toLocaleDateString()}` }
      );
      setNewToken(data.token);
      setManualTokens((prev) =>
        ([{ id: data.id, label: data.label, createdAt: data.createdAt, revokedAt: null, lastUsedAt: null }] as ManualToken[]).concat(prev)
      );
      refreshOnboarding();
    } catch (e) {
      setMintError(e instanceof Error ? e.message : String(e));
    } finally {
      setMinting(false);
    }
  }

  async function confirmRevoke() {
    if (!pendingRevoke) return;
    setRevoking(true);
    try {
      await api.delete(`/api/tokens/${pendingRevoke.id}`);
      const revokedAt = new Date().toISOString();
      setManualTokens((prev) => prev.map((t) => (t.id === pendingRevoke.id ? { ...t, revokedAt } : t)));
      setPendingRevoke(null);
      refreshOnboarding();
    } finally {
      setRevoking(false);
    }
  }

  const activeTokens = manualTokens.filter((t) => !t.revokedAt);

  return (
    <>
      <Page
        title="Connections"
        description="Connect MCP clients and manage access tokens"
        icon={Plug}
        width="narrow"
      >
        <div className="space-y-10">
        <GettingStarted
          newToken={newToken}
          minting={minting}
          mintError={mintError}
          onMint={mintToken}
        />

        <Section title="Auto-context">
          <Card>
            <CardContent className="flex items-center justify-between gap-4">
              <p className="text-muted-foreground text-sm">
                Lets the Claude Code plugin add relevant memory to every message and save facts
                from your sessions. When off, the server does neither.
              </p>
              <Switch
                aria-label="Auto-context"
                checked={hookEnabled ?? true}
                disabled={hookEnabled === null || hookToggling}
                onCheckedChange={toggleHookEnabled}
              />
            </CardContent>
          </Card>
        </Section>

        <Section title="Connected clients">

          {loading ? (
            <div className="space-y-2">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="h-4 w-64" />
              <Skeleton className="h-4 w-52" />
            </div>
          ) : error ? (
            <ErrorState title="Couldn't load connections" description={error} className="py-10" />
          ) : connections.length === 0 ? (
            <p className="text-muted-foreground text-sm">
              No connected clients yet — connect Claude.ai or Claude Code via OAuth to see them here.
            </p>
          ) : (
            <div className="space-y-2">
              {connections.map((conn) => (
                <Card key={conn.client_id}>
                  <CardContent className="flex items-center justify-between">
                    <div>
                      <p className="font-medium text-sm">{clientLabel(conn)}</p>
                      <p className="text-muted-foreground text-xs mt-1">
                        Connected {new Date(conn.granted_at).toLocaleDateString()} · Last used{" "}
                        {conn.last_used_at ? new Date(conn.last_used_at).toLocaleString() : "never"} ·{" "}
                        {conn.token_count} token{conn.token_count === 1 ? "" : "s"}
                      </p>
                    </div>
                    <Button variant="destructive" size="sm" onClick={() => setPendingDisconnect(conn)}>
                      Disconnect
                    </Button>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </Section>

        {!loading && !error && activeTokens.length > 0 && (
          <Section title="Tokens">
            <div className="space-y-2">
              {activeTokens.map((token) => (
                <Card key={token.id}>
                  <CardContent className="flex items-center justify-between">
                    <div>
                      <p className="font-medium text-sm">{token.label}</p>
                      <p className="text-muted-foreground text-xs mt-1">
                        Created {new Date(token.createdAt).toLocaleDateString()} · Last used{" "}
                        {token.lastUsedAt ? new Date(token.lastUsedAt).toLocaleString() : "never"}
                      </p>
                    </div>
                    <Button variant="destructive" size="sm" onClick={() => setPendingRevoke(token)}>
                      Revoke
                    </Button>
                  </CardContent>
                </Card>
              ))}
            </div>
          </Section>
        )}

        </div>
      </Page>

      <Dialog open={pendingDisconnect !== null} onOpenChange={(open) => !open && setPendingDisconnect(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Disconnect client?</DialogTitle>
            <DialogDescription>
              Disconnect &quot;{pendingDisconnect ? clientLabel(pendingDisconnect) : ""}&quot;? This
              revokes all active tokens for this client — it will need to reconnect via OAuth to
              use Continuum again.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setPendingDisconnect(null)}>Cancel</Button>
            <Button variant="destructive" onClick={confirmDisconnect} disabled={disconnecting}>
              {disconnecting ? "Disconnecting…" : "Disconnect"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={pendingRevoke !== null} onOpenChange={(open) => !open && setPendingRevoke(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Revoke token?</DialogTitle>
            <DialogDescription>
              Revoke &quot;{pendingRevoke?.label}&quot;? Anything using it stops working within a
              minute.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setPendingRevoke(null)}>Cancel</Button>
            <Button variant="destructive" onClick={confirmRevoke} disabled={revoking}>
              {revoking ? "Revoking…" : "Revoke"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
