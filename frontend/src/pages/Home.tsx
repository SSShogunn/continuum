import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { useUser } from "@clerk/react";
import { ArrowRight, Play, RotateCcw } from "lucide-react";
import { AUTHOR_NAME, AUTHOR_URL } from "@/components/built-by";
import { ContinuumMark } from "@/components/continuum-mark";
import { useReturningVisitor } from "@/lib/returning-visitor";
import demoVideo from "@/assets/continuum-demo.mp4";
import demoGraphFrame from "@/assets/continuum-demo-graph.jpg";
import styles from "./Home.module.css";

type Entity = { id: string; name: string; x: number; y: number; facts: number; labelDx: number; labelDy: number };
type Fact = { id: string; from: string; to: string; verb: string; sentence: string };

const EXAMPLE_MEMORY =
  "Priya prefers pnpm, writes her services in Go, and maintains the api service, which deploys to Fly.io.";

const ENTITIES: Entity[] = [
  { id: "priya", name: "Priya", x: 300, y: 250, facts: 3, labelDx: 20, labelDy: -14 },
  { id: "pnpm", name: "pnpm", x: 110, y: 112, facts: 1, labelDx: -12, labelDy: -16 },
  { id: "go", name: "Go", x: 520, y: 96, facts: 1, labelDx: 14, labelDy: -12 },
  { id: "api", name: "api service", x: 470, y: 392, facts: 2, labelDx: 16, labelDy: 22 },
  { id: "fly", name: "Fly.io", x: 172, y: 448, facts: 1, labelDx: -14, labelDy: 26 },
];

const FACTS: Fact[] = [
  { id: "F-0412", from: "priya", to: "pnpm", verb: "prefers", sentence: "Priya prefers pnpm over npm." },
  { id: "F-0413", from: "priya", to: "go", verb: "writes", sentence: "Priya writes her services in Go." },
  { id: "F-0414", from: "priya", to: "api", verb: "maintains", sentence: "Priya maintains the api service." },
  { id: "F-0415", from: "api", to: "fly", verb: "deploys to", sentence: "The api service deploys to Fly.io." },
];

const STEPS = [
  { title: "Connect", body: "Point any MCP-compatible client at your Continuum endpoint." },
  { title: "Consent", body: "Authorize via OAuth 2.0 — you control exactly what gets shared." },
  { title: "Remember", body: "Facts, preferences, and context are extracted and filed automatically." },
  { title: "Recall", body: "Every future session picks up right where the last one left off." },
];

const TOOLS = [
  { name: "memory_save", desc: "Save, update, append to or re-tier a memory entry" },
  { name: "memory_search", desc: "Semantic search over memories and extracted facts" },
  { name: "memory_list", desc: "List saved memory entries" },
  { name: "memory_delete", desc: "Delete a memory entry" },
  { name: "memory_list_projects", desc: "List the projects your memories belong to" },
];

const REVISIONS = [
  { sentence: "Priya edits code in Vim.", x: 196, y: 78 },
  { sentence: "Priya edits code in Vim, tab width 2.", x: 262, y: 66 },
  { sentence: "Priya switched to Neovim.", x: 330, y: 80 },
  { sentence: "Priya uses Neovim, tab width 4.", x: 392, y: 106 },
];

const EPOCH_BASE = Date.UTC(2026, 2, 2);
const DAY = 86_400_000;

function epochLabel(revision: number) {
  return new Date(EPOCH_BASE + revision * 11 * DAY).toISOString().slice(0, 10);
}

function starRadius(facts: number) {
  return 3.5 + facts * 2.6;
}

function entityById(id: string) {
  return ENTITIES.find((entity) => entity.id === id)!;
}

const POLE = { x: 800, y: 2700 };
const PARALLELS = [1800, 1950, 2100, 2250, 2400, 2550];
const MERIDIANS = [-24, -18, -12, -6, 0, 6, 12, 18, 24];

function polar(radius: number, degrees: number) {
  const radians = (degrees * Math.PI) / 180;
  return { x: POLE.x + radius * Math.sin(radians), y: POLE.y - radius * Math.cos(radians) };
}

function parallelPath(radius: number) {
  const start = polar(radius, -32);
  const end = polar(radius, 32);
  return `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} A ${radius} ${radius} 0 0 1 ${end.x.toFixed(1)} ${end.y.toFixed(1)}`;
}

function meridianPath(degrees: number) {
  const inner = polar(1700, degrees);
  const outer = polar(2800, degrees);
  return `M ${inner.x.toFixed(1)} ${inner.y.toFixed(1)} L ${outer.x.toFixed(1)} ${outer.y.toFixed(1)}`;
}

function ChartGrid() {
  return (
    <svg className={styles.grid} viewBox="0 0 1600 1000" preserveAspectRatio="xMidYMid slice" aria-hidden>
      {PARALLELS.map((radius) => (
        <path key={radius} d={parallelPath(radius)} />
      ))}
      {MERIDIANS.map((degrees) => (
        <path key={degrees} d={meridianPath(degrees)} />
      ))}
      {MERIDIANS.map((degrees, index) => {
        const point = polar(2560, degrees);
        return (
          <text key={`h-${degrees}`} x={point.x + 6} y={point.y - 8} className={styles.gridLabel}>
            {`${(17 - index) % 24}h`}
          </text>
        );
      })}
    </svg>
  );
}

function Constellation() {
  return (
    <svg
      className={styles.constellation}
      viewBox="0 0 640 520"
      role="img"
      aria-label="Example: one memory split into five entities connected by four facts"
    >
      {FACTS.map((fact, index) => {
        const from = entityById(fact.from);
        const to = entityById(fact.to);
        const midX = (from.x + to.x) / 2;
        const midY = (from.y + to.y) / 2;
        let angle = (Math.atan2(to.y - from.y, to.x - from.x) * 180) / Math.PI;
        if (angle > 90) angle -= 180;
        if (angle < -90) angle += 180;
        return (
          <g key={fact.id} style={{ "--i": index } as CSSProperties}>
            <line
              className={styles.factLine}
              x1={from.x}
              y1={from.y}
              x2={to.x}
              y2={to.y}
              pathLength={1}
            />
            <text
              className={styles.factVerb}
              x={midX}
              y={midY}
              dy={-8}
              textAnchor="middle"
              transform={`rotate(${angle.toFixed(1)} ${midX} ${midY})`}
            >
              {fact.verb}
            </text>
          </g>
        );
      })}
      {ENTITIES.map((entity, index) => (
        <g key={entity.id} className={styles.star} style={{ "--i": index } as CSSProperties}>
          <circle className={styles.starHalo} cx={entity.x} cy={entity.y} r={starRadius(entity.facts) + 5} />
          <circle className={styles.starBody} cx={entity.x} cy={entity.y} r={starRadius(entity.facts)} />
          <text
            className={styles.starName}
            x={entity.x + entity.labelDx}
            y={entity.y + entity.labelDy}
            textAnchor={entity.labelDx < 0 ? "end" : "start"}
          >
            {entity.name}
          </text>
        </g>
      ))}
    </svg>
  );
}

function MagnitudeKey() {
  return (
    <dl className={styles.magnitudeKey}>
      {[1, 2, 3].map((count) => (
        <div key={count} className={styles.magnitudeRow}>
          <dt>
            <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden>
              <circle cx="12" cy="12" r={starRadius(count) * 0.8} fill="currentColor" />
            </svg>
          </dt>
          <dd>
            {count === 3 ? "3+" : count} {count === 1 ? "fact" : "facts"}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function ProperMotion({ history }: { history: number[] }) {
  const priya = { x: 300, y: 300 };
  const current = history[0];
  const trail = [...history].reverse();
  return (
    <svg className={styles.motionChart} viewBox="0 0 560 360" role="img" aria-label="The fact's past positions stay on the chart, marked by epoch">
      <ChartGridLines />
      {trail.length > 1 && (
        <polyline
          className={styles.motionTrail}
          points={trail.map((revision) => `${REVISIONS[revision].x + 40},${REVISIONS[revision].y + 30}`).join(" ")}
        />
      )}
      {trail.slice(0, -1).map((revision) => {
        const point = REVISIONS[revision];
        return (
          <g key={revision}>
            <line className={styles.supersededLine} x1={priya.x} y1={priya.y} x2={point.x + 40} y2={point.y + 30} />
            <circle className={styles.supersededStar} cx={point.x + 40} cy={point.y + 30} r={7} />
            <text className={styles.epochTag} x={point.x + 40} y={point.y + 6} textAnchor="middle">
              {epochLabel(revision).slice(5)}
            </text>
          </g>
        );
      })}
      <g key={`current-${current}`} className={styles.currentFact}>
        <line className={styles.currentLine} x1={priya.x} y1={priya.y} x2={REVISIONS[current].x + 40} y2={REVISIONS[current].y + 30} />
        <circle className={styles.currentStar} cx={REVISIONS[current].x + 40} cy={REVISIONS[current].y + 30} r={9} />
        <text className={styles.epochTagCurrent} x={REVISIONS[current].x + 40} y={REVISIONS[current].y + 6} textAnchor="middle">
          {epochLabel(current).slice(5)}
        </text>
      </g>
      <circle className={styles.starBody} cx={priya.x} cy={priya.y} r={starRadius(3)} />
      <text className={styles.starName} x={priya.x + 22} y={priya.y + 6}>
        Priya
      </text>
    </svg>
  );
}

function ChartGridLines() {
  return (
    <g className={styles.miniGrid} aria-hidden>
      {[60, 140, 220, 300].map((y) => (
        <line key={`y-${y}`} x1={0} y1={y} x2={560} y2={y} />
      ))}
      {[80, 200, 320, 440].map((x) => (
        <line key={`x-${x}`} x1={x} y1={0} x2={x} y2={360} />
      ))}
    </g>
  );
}

function GithubMark() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="currentColor" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

export default function Home() {
  const { isSignedIn, isLoaded } = useUser();
  const [saveCount, setSaveCount] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [plateLive, setPlateLive] = useState(false);
  const plateRef = useRef<HTMLElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const signedIn = isLoaded && isSignedIn;
  const returning = useReturningVisitor(isSignedIn);
  const lastRevision = REVISIONS.length - 1;

  const history: number[] = [];
  for (let revision = saveCount; revision >= 0; revision -= 1) {
    history.push(revision);
  }

  useEffect(() => {
    const plate = plateRef.current;
    if (!plate) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setPlateLive(true);
          observer.disconnect();
        }
      },
      { threshold: 0.35 },
    );
    observer.observe(plate);
    return () => observer.disconnect();
  }, []);

  function startVideo() {
    setPlaying(true);
    void videoRef.current?.play();
  }

  return (
    <main className={styles.page}>
      <section className={styles.hero}>
        <ChartGrid />

        <header className={styles.masthead}>
          <Link to="/" className={styles.brand}>
            <ContinuumMark className={styles.brandMark} />
            Continuum
          </Link>
          <nav className={styles.mastNav} aria-label="Primary">
            <a
              href="https://github.com/SSShogunn/continuum"
              target="_blank"
              rel="noopener noreferrer"
              className={styles.mastLink}
            >
              <GithubMark />
              <span className={styles.mastLinkText}>GitHub</span>
            </a>
            {signedIn ? (
              <Link to="/dashboard" className={styles.mastLink}>
                Dashboard
              </Link>
            ) : (
              <Link to="/sign-in" className={styles.mastLink}>
                Sign in
              </Link>
            )}
          </nav>
        </header>

        <div className={styles.heroBody}>
          <div className={styles.heroCopy}>
            <h1 className={styles.headline}>
              Facts, not blobs.
              <span className={styles.headlineSecond}>Continuum charts what your AI remembers.</span>
            </h1>
            <p className={styles.lede}>
              Persistent memory for any MCP client. Each save becomes entities and one-sentence
              facts you can search one by one. A changed fact is kept, dated and marked
              superseded.
            </p>
            <div className={styles.ctaRow}>
              {signedIn ? (
                <Link to="/dashboard" className={styles.ctaPrimary}>
                  Go to dashboard
                  <ArrowRight size={16} aria-hidden />
                </Link>
              ) : (
                returning ? (
                  <Link to="/sign-in" className={styles.ctaPrimary}>
                    Welcome back, sign in
                    <ArrowRight size={16} aria-hidden />
                  </Link>
                ) : (
                  <>
                    <Link to="/sign-up" className={styles.ctaPrimary}>
                      Get started
                      <ArrowRight size={16} aria-hidden />
                    </Link>
                    <Link to="/sign-in" className={styles.ctaSecondary}>
                      Sign in
                    </Link>
                  </>
                )
              )}
            </div>
            <p className={styles.clients}>Works with Claude.ai, Claude Code, and any MCP client.</p>
          </div>

          <figure ref={plateRef} className={styles.plate} data-live={plateLive || undefined}>
            <blockquote className={styles.sourceMemory}>
              <span className={styles.sourceTag}>memory_save</span>
              {EXAMPLE_MEMORY}
            </blockquote>
            <Constellation />
            <figcaption className={styles.plateCaption}>
              <span>One example memory · 5 entities · 4 facts</span>
              <MagnitudeKey />
            </figcaption>
          </figure>
        </div>
      </section>

      <section className={`${styles.band} ${styles.paper}`}>
        <div className={styles.inner}>
          <div className={styles.splitHead}>
            <h2 className={styles.sectionHeading}>One memory, catalogued as four facts</h2>
            <p className={styles.sectionLede}>
              Other memory tools store that sentence as one blob with one embedding. Continuum
              files each relationship separately, so a search for “where does the api run?”
              lands on the exact fact, not a paragraph that happens to mention it.
            </p>
          </div>
          <div className={styles.tableWrap}>
            <table className={`${styles.catalogue} ${styles.factTable}`}>
              <thead>
                <tr>
                  <th scope="col">Fact</th>
                  <th scope="col">From</th>
                  <th scope="col">Relation</th>
                  <th scope="col">To</th>
                  <th scope="col">Sentence, embedded on its own</th>
                </tr>
              </thead>
              <tbody>
                {FACTS.map((fact) => (
                  <tr key={fact.id}>
                    <td className={styles.mono}>{fact.id}</td>
                    <td>{entityById(fact.from).name}</td>
                    <td className={styles.relation}>{fact.verb}</td>
                    <td>{entityById(fact.to).name}</td>
                    <td className={styles.sentence}>{fact.sentence}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className={styles.footnote}>
            Entities are resolved against ones already known, so “Priya” is never filed twice.
            Example data.
          </p>
        </div>
      </section>

      <section className={`${styles.band} ${styles.deep}`}>
        <div className={styles.inner}>
          <h2 className={styles.sectionHeading}>Watch it remember</h2>
          <div className={styles.videoPlate}>
            <span className={styles.corner} data-pos="tl" aria-hidden />
            <span className={styles.corner} data-pos="tr" aria-hidden />
            <span className={styles.corner} data-pos="bl" aria-hidden />
            <span className={styles.corner} data-pos="br" aria-hidden />
            {!playing && (
              <button type="button" className={styles.videoCover} onClick={startVideo}>
                <img className={styles.videoCoverImage} src={demoGraphFrame} alt="" />
                <span className={styles.playDisc} aria-hidden>
                  <Play size={26} fill="currentColor" />
                </span>
                <span className={styles.videoCoverText}>Play the 89-second demo</span>
              </button>
            )}
            <video
              ref={videoRef}
              className={styles.video}
              src={demoVideo}
              controls={playing}
              preload="none"
              playsInline
              aria-label="Continuum demo: saving a memory, injecting it into the next prompt, and building the knowledge graph"
            />
          </div>
          <p className={styles.videoCaption}>
            89 seconds: a memory is saved, injected into the next prompt, and the
            knowledge graph fills in.
          </p>
        </div>
      </section>

      <section className={`${styles.band} ${styles.paper}`}>
        <div className={styles.inner}>
          <h2 className={styles.sectionHeading}>Connect once. Every session after that remembers.</h2>
          <ol className={styles.track}>
            {STEPS.map((step, index) => (
              <li key={step.title} className={styles.trackStop} style={{ "--i": index } as CSSProperties}>
                <span className={styles.trackStar} aria-hidden />
                <h3 className={styles.trackTitle}>{step.title}</h3>
                <p className={styles.trackBody}>{step.body}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className={`${styles.band} ${styles.chartBand}`}>
        <div className={`${styles.inner} ${styles.motionLayout}`}>
          <div className={styles.motionCopy}>
            <h2 className={styles.sectionHeading}>Superseded, never deleted</h2>
            <p className={styles.sectionLede}>
              Re-saving a memory doesn&apos;t add a second, half-contradicting entry. The prior
              fact keeps its place on the chart, dated and marked superseded, while search only
              surfaces the current one.
            </p>
            {saveCount < lastRevision ? (
              <button type="button" className={styles.resave} onClick={() => setSaveCount((n) => n + 1)}>
                <RotateCcw size={15} aria-hidden />
                Re-save this memory
              </button>
            ) : (
              <button type="button" className={styles.resave} onClick={() => setSaveCount(0)}>
                <RotateCcw size={15} aria-hidden />
                Start over
              </button>
            )}
          </div>
          <div className={styles.motionPlate}>
            <ProperMotion history={history} />
            <table className={styles.epochTable} aria-live="polite">
              <thead>
                <tr>
                  <th scope="col">Epoch</th>
                  <th scope="col">Fact</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {history.map((revision, index) => (
                  <tr key={revision} className={index === 0 ? styles.epochCurrent : styles.epochOld}>
                    <td className={styles.mono}>{epochLabel(revision)}</td>
                    <td>{REVISIONS[revision].sentence}</td>
                    <td className={styles.status}>{index === 0 ? "current" : "superseded"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section className={`${styles.band} ${styles.paper}`}>
        <div className={styles.inner}>
          <div className={styles.splitHead}>
            <h2 className={styles.sectionHeading}>The tools your client gets</h2>
            <p className={styles.sectionLede}>
              Exposed over MCP, so the same memory answers in Claude.ai, Claude Code, or anything
              else that speaks the protocol.
            </p>
          </div>
          <div className={styles.tableWrap}>
            <table className={`${styles.catalogue} ${styles.toolTable}`}>
              <thead>
                <tr>
                  <th scope="col">Tool</th>
                  <th scope="col">What it does</th>
                </tr>
              </thead>
              <tbody>
                {TOOLS.map((tool) => (
                  <tr key={tool.name}>
                    <td className={styles.mono}>{tool.name}</td>
                    <td>{tool.desc}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section className={`${styles.band} ${styles.closing}`}>
        <ChartGrid />
        <div className={`${styles.inner} ${styles.closingInner}`}>
          <h2 className={styles.closingHeading}>Connect once. Remembered everywhere.</h2>
          <div className={styles.ctaRow}>
            {signedIn ? (
              <Link to="/dashboard" className={styles.ctaPrimary}>
                Go to dashboard
                <ArrowRight size={16} aria-hidden />
              </Link>
            ) : returning ? (
              <Link to="/sign-in" className={styles.ctaPrimary}>
                Welcome back, sign in
                <ArrowRight size={16} aria-hidden />
              </Link>
            ) : (
              <Link to="/sign-up" className={styles.ctaPrimary}>
                Get started
                <ArrowRight size={16} aria-hidden />
              </Link>
            )}
          </div>
        </div>
      </section>

      <footer className={styles.footer}>
        <div className={styles.footerInner}>
          <span className={styles.footerMark}>
            <ContinuumMark className={styles.footerLogo} />
            Continuum
            <span aria-hidden>·</span>
            <span>
              Built by{" "}
              <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer" className={styles.footerLink}>
                {AUTHOR_NAME}
              </a>
            </span>
          </span>
          <span className={styles.footerLinks}>
            <Link to="/privacy" className={styles.footerNavLink}>
              Privacy
            </Link>
            <a
              href="https://github.com/SSShogunn/continuum"
              target="_blank"
              rel="noopener noreferrer"
              className={styles.footerNavLink}
            >
              <GithubMark />
              GitHub
            </a>
          </span>
        </div>
      </footer>
    </main>
  );
}
