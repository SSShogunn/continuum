import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ContinuumMark } from "@/components/continuum-mark";
import { AUTHOR_NAME, AUTHOR_URL, BuiltBy } from "@/components/built-by";

const LAST_UPDATED = "December 31, 2026";
const REPO_URL = "https://github.com/SSShogunn/continuum";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="font-heading text-lg font-semibold tracking-tight">{title}</h2>
      <div className="space-y-3 text-sm leading-relaxed text-muted-foreground [&_strong]:font-medium [&_strong]:text-foreground">
        {children}
      </div>
    </section>
  );
}

export default function Privacy() {
  return (
    <main className="min-h-screen bg-background px-4 py-12 sm:py-16">
      <div className="mx-auto w-full max-w-2xl">
        <Link
          to="/"
          className="mb-10 flex items-center gap-2 font-heading text-[1.05rem] font-semibold tracking-tight"
        >
          <ContinuumMark className="size-4 shrink-0 text-primary" />
          Continuum
        </Link>

        <header className="mb-10 space-y-2 border-b pb-8">
          <p className="font-mono text-[0.68rem] tracking-[0.08em] text-muted-foreground uppercase">
            Last updated {LAST_UPDATED}
          </p>
          <h1 className="font-heading text-3xl font-semibold tracking-tight">Privacy policy</h1>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Continuum is a personal memory service for AI assistants, built and run by{" "}
            <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
              {AUTHOR_NAME}
            </a>
            . This page explains what the hosted instance at continuum.sshogunn.org stores, who
            processes it, and how you remove it. The short version: your memories are yours, they
            are never sold or used for advertising, and you can export or delete everything at any
            time.
          </p>
        </header>

        <div className="space-y-10">
          <Section title="What we store">
            <p>
              <strong>Account details.</strong> Your email address, name and profile picture, plus
              the sign-in method you used (email, Google or GitHub).
            </p>
            <p>
              <strong>Your memories.</strong> The entries you or your AI clients save: their name,
              description, content, category and project. Each entry also gets a numeric embedding
              so it can be found by meaning.
            </p>
            <p>
              <strong>Your knowledge graph.</strong> The people, places, tools and other entities
              extracted from your memories, and the one-sentence facts that link them.
            </p>
            <p>
              <strong>Project details.</strong> When the Claude Code plugin is installed, the git
              remote URL and folder path of the repository you are working in, used to file
              memories under the right project.
            </p>
            <p>
              <strong>Prompts.</strong> The plugin sends each prompt, with a few recent turns of the
              conversation, so relevant memory can be added to it. With automatic capture on, the first
              200 characters of the prompt appear in your activity log. Folders and repositories you
              exclude in the plugin's settings send no prompts.
            </p>
            <p>
              <strong>Secrets.</strong> Before sending prompts, the plugin removes common password
              and key patterns. It cannot recognise every secret.
            </p>
            <p>
              <strong>Conversations.</strong> With automatic capture on, which it is by default, the
              Claude Code plugin sends each of your prompts and the assistant's final answer. The
              server keeps this text, and facts and notes are extracted from it. Tool output and file
              contents are not sent unless they are repeated in a prompt or an answer. You can turn
              capture off, or exclude folders and repositories, in the plugin's settings.
            </p>
            <p>
              <strong>Activity logs.</strong> Each tool call your clients make: the tool name, its
              arguments and response, whether it succeeded, and how long it took. These power the
              Usage and Activity pages, and are deleted automatically after 30 days.
            </p>
            <p>
              <strong>Connections.</strong> The AI clients you have authorised, and the tokens that
              let them reach your memory.
            </p>
          </Section>

          <Section title="How it is used">
            <p>
              Only to run Continuum for you: saving and searching your memories, injecting relevant
              ones into your AI sessions, building your knowledge graph, and showing you your own
              usage. Nothing you store is sold, shared for advertising, or used to train models.
            </p>
            <p>
              Your data is not read by the operator except where needed to keep the service
              running, fix a problem you report, or respond to a legal obligation.
            </p>
          </Section>

          <Section title="Who processes it">
            <p>
              <strong>Clerk</strong> handles sign-in and stores your account details.
            </p>
            <p>
              <strong>OpenAI</strong> receives the text of saved memories and session transcripts
              through its API, to extract facts and entities. Under OpenAI's API terms this data is
              not used to train their models.
            </p>
            <p>
              <strong>Cloudflare</strong> carries traffic between your browser or AI client and the
              server, and terminates HTTPS.
            </p>
            <p>
              <strong>Google Fonts</strong> serves the typefaces used by this site.
            </p>
            <p>
              <strong>GitHub</strong> receives a request from the Claude Code plugin, at most once a
              day, asking for the latest released version. It carries none of your Continuum data,
              though like any web request it shows GitHub your IP address.
            </p>
            <p>
              Memories, embeddings, the knowledge graph and activity logs are stored in a database
              on a server operated by {AUTHOR_NAME}. Embeddings are computed on that server and are
              not sent to any third party.
            </p>
          </Section>

          <Section title="Cookies and local storage">
            <p>
              Clerk sets the cookies needed to keep you signed in. The site stores your theme and
              selected project in your browser's local storage. There are no analytics or
              advertising trackers.
            </p>
          </Section>

          <Section title="Keeping and deleting your data">
            <p>
              Your data is kept for as long as your account exists. You can delete individual
              memories or whole projects at any time, and export everything from the Export page.
            </p>
            <p>
              Deleting your account from Settings permanently removes your memories, knowledge
              graph, activity logs, connections and sign-in account.
            </p>
          </Section>

          <Section title="Security">
            <p>
              Connections use HTTPS. AI clients sign in through OAuth with PKCE or with a token
              you create, which expires after one year. Both can be revoked at any time. No system
              is perfectly secure, so avoid storing secrets such as passwords or API keys as
              memories.
            </p>
          </Section>

          <Section title="Children">
            <p>Continuum is not intended for anyone under 13, and does not knowingly collect their data.</p>
          </Section>

          <Section title="Changes and contact">
            <p>
              If this policy changes, the date above is updated. Questions can be raised on{" "}
              <a href={`${REPO_URL}/issues`} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
                GitHub
              </a>
              .
            </p>
          </Section>
        </div>

        <footer className="mt-14 flex flex-wrap items-center justify-between gap-3 border-t pt-6 font-mono text-xs text-muted-foreground">
          <BuiltBy />
          <Link to="/" className="transition-colors hover:text-foreground">
            ← Back to home
          </Link>
        </footer>
      </div>
    </main>
  );
}
