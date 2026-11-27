import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import { BrandMark, Icon } from "./components/Icon";
import { Status, fail, info, ok, type StatusMsg } from "./components/Status";
import { AnalyzePage } from "./pages/AnalyzePage";
import { ChatPage } from "./pages/ChatPage";
import { ListPage } from "./pages/ListPage";
import { SetupPage } from "./pages/SetupPage";
import { TranscriptPage } from "./pages/TranscriptPage";
import type { Meeting } from "./types";

// Routes: "/" is the chatbot; every other section has its own URL.
// All pages stay mounted and are only hidden, so leaving a page keeps a running live
// recording, the chat conversation, analysis results and in-flight requests.
const PAGES = [
  { id: "setup", path: "/live" },
  { id: "transcript", path: "/upload" },
  { id: "analyze", path: "/summary" },
  { id: "list", path: "/meetings" },
] as const;
type PageId = (typeof PAGES)[number]["id"];
type Route = "home" | PageId;

/** Pages that act on the selected meeting show the meeting picker. */
const USES_SELECTION: ReadonlySet<PageId> = new Set<PageId>(["setup", "analyze"]);

const pathOf = (route: Route) => (route === "home" ? "/" : PAGES.find((p) => p.id === route)!.path);
function routeFromPath(path: string): Route {
  const clean = path.replace(/\/+$/, "") || "/";
  return PAGES.find((p) => p.path === clean)?.id ?? "home";
}

export default function App() {
  const [route, setRoute] = useState<Route>(() => routeFromPath(window.location.pathname));
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [focusOnRoute, setFocusOnRoute] = useState(false);
  // Bumped when any page changes a meeting, so other pages re-read it from the backend.
  const [rev, setRev] = useState(0);
  const onUpdated = useCallback(() => setRev((r) => r + 1), []);

  const labels: Record<Route, string> = {
    home: "Chat",
    setup: "Live meeting",
    transcript: "Upload",
    analyze: "Summary",
    list: "Meetings",
  };
  const titles: Record<PageId, string> = {
    setup: "Live meeting",
    transcript: "New meeting from a recording",
    analyze: "Meeting summary",
    list: "All meetings",
  };
  const blurbs: Record<PageId, string> = {
    setup: "Create a meeting, enroll voices, and transcribe live from the mic.",
    transcript: "Upload a recording; speakers are separated and saved as a new meeting.",
    analyze: "Pull the summary, decisions and action items out of the transcript.",
    list: "Every meeting so far, at a glance.",
  };

  // ── Routing ──────────────────────────────────────────────────
  const go = useCallback((next: Route) => {
    if (window.location.pathname !== pathOf(next)) window.history.pushState(null, "", pathOf(next));
    setRoute(next);
    setFocusOnRoute(true);
    window.scrollTo(0, 0);
  }, []);

  useEffect(() => {
    // Unknown paths (and the old /chat) fall back to the chat home.
    if (route === "home" && window.location.pathname !== "/") window.history.replaceState(null, "", "/");
    const onPop = () => {
      setRoute(routeFromPath(window.location.pathname));
      setFocusOnRoute(true);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Title per page; after in-app navigation, move focus to the new page's heading.
  useEffect(() => {
    document.title = route === "home" ? "Meeting Recap" : `${labels[route]} — Meeting Recap`;
    setConfirmDelete(false);
    if (focusOnRoute) {
      document.getElementById(`title-${route}`)?.focus({ preventScroll: true });
      setFocusOnRoute(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route]);

  /** Same-tab navigation for in-app links; modified clicks (new tab, etc.) behave normally. */
  const linkProps = (to: Route) => ({
    href: pathOf(to),
    onClick: (e: React.MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      go(to);
    },
  });

  // ── Data ─────────────────────────────────────────────────────
  const refresh = useCallback(
    async (select?: number | null) => {
      try {
        const list = await api.listMeetings();
        setMeetings(list);
        setSelectedId((cur) => {
          const want = select !== undefined ? select : cur;
          if (want != null && list.some((m) => m.id === want)) return want;
          return list[0]?.id ?? null;
        });
      } catch (err) {
        setStatus(fail(`Could not load meetings: ${errorMessage(err)}`));
      }
    },
    [],
  );

  useEffect(() => {
    refresh();
    // Load once on start; switching the language should not refetch the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selected = meetings.find((m) => m.id === selectedId) ?? null;

  async function doDelete() {
    if (!selected) return;
    setConfirmDelete(false);
    try {
      await api.deleteMeeting(selected.id);
      setStatus(
        ok(`Deleted meeting #${selected.id} ${selected.title}.`),
      );
      await refresh(null);
    } catch (err) {
      setStatus(fail(`Could not delete: ${errorMessage(err)}`));
    }
  }

  const isHome = route === "home";
  const NAV: Route[] = ["home", "setup", "transcript", "analyze", "list"];

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        {"Skip to content"}
      </a>

      <header className="site-header">
        <div className="header-inner">
          <a className="brand" {...linkProps("home")}>
            <BrandMark />
            <span className="brand-name">Meeting Recap</span>
          </a>
          <nav className="top-nav" aria-label={"Main"}>
            {NAV.map((id) => (
              <a key={id} {...linkProps(id)} className="nav-link" aria-current={route === id ? "page" : undefined}>
                {labels[id]}
              </a>
            ))}
          </nav>
          <div className="header-actions">
            <a className="btn-dark" {...linkProps("setup")}>
              <Icon name="mic" size={16} />
              {"New meeting"}
            </a>
          </div>
        </div>
      </header>

      <main id="main" className={isHome ? "main-home" : "main-page"}>
        {/* The chat home. Always mounted so the conversation survives page changes. */}
        <section className="panel" hidden={!isHome} aria-labelledby="title-home">
          <ChatPage
            meetingId={selectedId}
            meetings={meetings}
            onSelectMeeting={setSelectedId}
            onNavigate={(to) => go(to)}
          />
          {status?.tone === "error" && (
            <div className="chat-status">
              <Status msg={status} />
            </div>
          )}
        </section>

        <div className="workspace" hidden={isHome}>
          {!isHome && USES_SELECTION.has(route) && (
            <div className="context-bar">
              <label className="context-select">
                <span className="eyebrow">{"Current meeting"}</span>
                <select
                  value={selectedId ?? ""}
                  onChange={(e) => {
                    setSelectedId(e.target.value ? Number(e.target.value) : null);
                    setConfirmDelete(false);
                  }}
                >
                  {meetings.length === 0 && <option value="">{"(no meetings)"}</option>}
                  {meetings.map((m) => (
                    <option key={m.id} value={m.id}>
                      #{m.id} · {m.title}
                    </option>
                  ))}
                </select>
              </label>
              <div className="context-actions">
                <button className="ghost" onClick={() => refresh()}>
                  <Icon name="refresh" />
                  {"Refresh"}
                </button>
                {confirmDelete ? (
                  <>
                    <button className="danger" onClick={doDelete}>
                      <Icon name="trash" />
                      {"Yes, delete"}
                    </button>
                    <button
                      className="ghost"
                      onClick={() => {
                        setConfirmDelete(false);
                        setStatus(info("Delete cancelled."));
                      }}
                    >
                      {"Cancel"}
                    </button>
                  </>
                ) : (
                  <button
                    className="ghost danger-text"
                    disabled={!selected}
                    onClick={() => {
                      setConfirmDelete(true);
                      setStatus(
                        info(
                          "The transcript, voice enrollments, recordings and this meeting's chatbot history will be deleted for good.",
                        ),
                      );
                    }}
                  >
                    <Icon name="trash" />
                    {"Delete"}
                  </button>
                )}
              </div>
              <div className="context-status">
                <Status msg={status} />
              </div>
            </div>
          )}
          {!isHome && !USES_SELECTION.has(route) && status?.tone === "error" && <Status msg={status} />}

          {PAGES.map(({ id }) => (
            <div key={id} className="panel" hidden={route !== id}>
              <div className="section-head">
                <h1 id={`title-${id}`} className="section-title" tabIndex={-1}>
                  {titles[id]}
                </h1>
                <p className="section-blurb">{blurbs[id]}</p>
              </div>
              {id === "setup" && (
                <SetupPage meetingId={selectedId} rev={rev} onUpdated={onUpdated} onCreated={(m) => refresh(m.id)} />
              )}
              {id === "transcript" && (
                <TranscriptPage
                  onCreated={async (m) => {
                    await refresh(m.id);
                    onUpdated();
                  }}
                />
              )}
              {id === "analyze" && <AnalyzePage meetingId={selectedId} rev={rev} onUpdated={onUpdated} />}
              {id === "list" && <ListPage meetings={meetings} rev={rev} />}
            </div>
          ))}
        </div>
      </main>
    </div>
  );
}
