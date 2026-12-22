import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import { BrandMark, Icon } from "./components/Icon";
import { MeetingSidebar } from "./components/MeetingSidebar";
import { NavMenu } from "./components/NavMenu";
import { UserMenu } from "./components/UserMenu";
import { Status, fail, info, ok, type StatusMsg } from "./components/Status";
import { AnalyzePage } from "./pages/AnalyzePage";
import { ChatPage } from "./pages/ChatPage";
import { ListPage } from "./pages/ListPage";
import { SetupPage } from "./pages/SetupPage";
import {
  SETTINGS_SECTIONS,
  SettingsPage,
  SettingsSidebar,
  settingsSectionFromHash,
  type SettingsSection,
} from "./pages/SettingsPage";
import { RecurringPage } from "./pages/RecurringPage";
import { TranscriptPage } from "./pages/TranscriptPage";
import type { Meeting, Series } from "./types";

// Routes: "/" is the chatbot; every other section has its own URL.
// All pages stay mounted and are only hidden, so leaving a page keeps a running live
// recording, the chat conversation, analysis results and in-flight requests.
const PAGES = [
  { id: "recurring", path: "/recurring" },
  { id: "setup", path: "/live" },
  { id: "transcript", path: "/upload" },
  { id: "analyze", path: "/summary" },
  { id: "list", path: "/meetings" },
  { id: "settings", path: "/settings" },
] as const;
type PageId = (typeof PAGES)[number]["id"];
type Route = "home" | PageId;

/** Pages that act on the selected meeting show the meeting list in a left sidebar. */
const USES_SELECTION: ReadonlySet<PageId> = new Set<PageId>(["setup", "analyze"]);

const pathOf = (route: Route) => (route === "home" ? "/" : PAGES.find((p) => p.id === route)!.path);
function routeFromPath(path: string): Route {
  const clean = path.replace(/\/+$/, "") || "/";
  // Saved speakers moved into Settings; old links and bookmarks still land there.
  if (clean === "/speakers") return "settings";
  return PAGES.find((p) => p.path === clean)?.id ?? "home";
}

export default function App() {
  const [route, setRoute] = useState<Route>(() => routeFromPath(window.location.pathname));
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  // Recurring meetings: their names head the folded groups in the meeting sidebar.
  const [seriesList, setSeriesList] = useState<Series[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [focusOnRoute, setFocusOnRoute] = useState(false);
  // Bumped when any page changes a meeting, so other pages re-read it from the backend.
  const [rev, setRev] = useState(0);
  // Settings ▸ which part (left menu); kept in the URL hash so a reload stays on it.
  const [settingsSection, setSettingsSection] = useState<SettingsSection>(() => {
    if (window.location.pathname.replace(/\/+$/, "") === "/speakers") {
      window.history.replaceState(null, "", "/settings#speakers");
      return "speakers";
    }
    return settingsSectionFromHash(window.location.hash) ?? "slack";
  });
  const pickSettings = useCallback((s: SettingsSection) => {
    setSettingsSection(s);
    window.history.replaceState(window.history.state, "", `${window.location.pathname}#${s}`);
  }, []);
  const onUpdated = useCallback(() => setRev((r) => r + 1), []);
  // "Start new session" on a recurring meeting: the live setup opens with it attached.
  const [sessionFor, setSessionFor] = useState<Series | null>(null);
  // True while the Live meeting page is making a new meeting that does not exist yet.
  // Steps 2-3 then stay empty instead of showing (and recording into) the last selected meeting.
  const [draftNew, setDraftNew] = useState(false);
  // Bumped on every "new meeting" so step 1 starts from an empty form.
  const [draftKey, setDraftKey] = useState(0);
  const startNewMeeting = useCallback((series: Series | null) => {
    setSessionFor(series);
    setDraftNew(true);
    setDraftKey((k) => k + 1);
  }, []);

  const labels: Record<Route, string> = {
    home: "Chat",
    recurring: "Recurring",
    setup: "Live Meeting",
    transcript: "Upload",
    analyze: "Summary",
    list: "All Meetings",
    settings: "Settings",
  };
  const titles: Record<PageId, string> = {
    recurring: "Recurring Meetings",
    setup: "Live Meeting",
    transcript: "New Meeting From Recording",
    analyze: "Meeting Summary",
    list: "All Meetings",
    settings: "Settings",
  };
  const blurbs: Record<PageId, string> = {
    recurring:
      "A recurring meeting groups its sessions. After each session, tasks are compared with the ones it is already tracking.",
    setup: "Create a meeting, enroll voices, and transcribe live from the mic.",
    transcript: "Upload a recording; speakers are separated and saved as a new meeting.",
    analyze: "Pull the summary, decisions and action items out of the transcript.",
    list: "Every meeting so far, at a glance.",
    settings: "Slack channels and email addresses for meeting notes, your profile, saved speakers, the theme and the language results are written in.",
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
    document.title = route === "home" ? "Meetcap" : `${labels[route]} — Meetcap`;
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
        const [list, series] = await Promise.all([
          api.listMeetings(),
          api.listSeries().catch(() => null), // names only; the list still works without them
        ]);
        setMeetings(list);
        if (series) setSeriesList(series);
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

  // A recurring meeting made or renamed on the Recurring page: pick up its name.
  useEffect(() => {
    if (rev > 0) api.listSeries().then(setSeriesList).catch(() => undefined);
  }, [rev]);

  useEffect(() => {
    refresh();
    // Load once on start; switching the language should not refetch the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const drafting = route === "setup" && draftNew;

  async function doDelete(m: Meeting) {
    try {
      await api.deleteMeeting(m.id);
      setStatus(ok(`Deleted “${m.title}”.`));
      // Keep the current meeting unless it was the one deleted.
      await refresh(m.id === selectedId ? null : undefined);
    } catch (err) {
      setStatus(fail(`Could not delete: ${errorMessage(err)}`));
    }
  }

  const isHome = route === "home";
  const withMeetingSidebar = !isHome && USES_SELECTION.has(route as PageId);
  const withSidebar = withMeetingSidebar || route === "settings";
  // Settings: the open part (Profile, Theme, ...) is the page heading instead of "Settings".
  const settingsInfo = SETTINGS_SECTIONS.find((s) => s.id === settingsSection) ?? SETTINGS_SECTIONS[0];
  // Live Meeting: the heading is the meeting on screen (e.g. "Saturday Meeting"), or what is being made.
  const liveMeeting = drafting ? null : meetings.find((m) => m.id === selectedId);
  const setupTitle = liveMeeting?.title.trim()
    ? liveMeeting.title
    : sessionFor
      ? `New Session · ${sessionFor.name}`
      : "New Meeting";
  // Header: Chat · Meetings ▾ (Live Meeting, Upload, All Meetings, Recurring, Speakers) · Summary · Settings
  const MEETING_MENU: PageId[] = ["setup", "transcript", "list", "recurring"];

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        {"Skip to content"}
      </a>

      <header className="site-header">
        <div className="header-inner">
          <a className="brand" {...linkProps("home")}>
            <BrandMark />
            <span className="brand-name">Meetcap</span>
          </a>
          <nav className="top-nav" aria-label={"Main"}>
            <a {...linkProps("home")} className="nav-link" aria-current={route === "home" ? "page" : undefined}>
              {labels.home}
            </a>
            <NavMenu
              label={"Meetings"}
              items={MEETING_MENU.map((id) => ({
                key: id,
                label: labels[id],
                current: route === id,
                ...linkProps(id),
              }))}
            />
            {(["analyze", "settings"] as const).map((id) => (
              <a key={id} {...linkProps(id)} className="nav-link" aria-current={route === id ? "page" : undefined}>
                {labels[id]}
              </a>
            ))}
          </nav>
          <div className="header-actions">
            <a
              className="btn-dark"
              {...linkProps("setup")}
              onClickCapture={() => startNewMeeting(null)}
            >
              <Icon name="mic" size={16} />
              {"New Meeting"}
            </a>
            <UserMenu
              onProfile={() => {
                go("settings");
                pickSettings("profile");
              }}
            />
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
            rev={rev}
          />
          {status?.tone === "error" && (
            <div className="chat-status">
              <Status msg={status} />
            </div>
          )}
        </section>

        <div className={`workspace-layout ${withSidebar ? "with-sidebar" : ""}`} hidden={isHome}>
          {route === "settings" && <SettingsSidebar section={settingsSection} onSelect={pickSettings} />}
          {withMeetingSidebar && (
            <MeetingSidebar
              meetings={meetings}
              series={seriesList}
              selectedId={selectedId}
              drafting={drafting}
              onNew={route === "setup" ? () => startNewMeeting(sessionFor) : undefined}
              onSelect={(id) => {
                setSelectedId(id);
                setDraftNew(false);
                setStatus(null);
              }}
              onRefresh={() => refresh()}
              onConfirmDelete={() =>
                setStatus(
                  info(
                    "The transcript, voice enrollments, recordings and this meeting's chatbot history will be deleted for good.",
                  ),
                )
              }
              onCancelDelete={() => setStatus(info("Delete cancelled."))}
              onDelete={doDelete}
            />
          )}
        <div className="workspace">
          {withSidebar ? (
            status && (
              <div className="workspace-status">
                <Status msg={status} />
              </div>
            )
          ) : (
            !isHome && status?.tone === "error" && <Status msg={status} />
          )}

          {PAGES.map(({ id }) => (
            <div key={id} className="panel" hidden={route !== id}>
              <div className="section-head">
                <h1 id={`title-${id}`} className="section-title" tabIndex={-1}>
                  {id === "settings" ? settingsInfo.label : id === "setup" ? setupTitle : titles[id]}
                </h1>
                <p className="section-blurb">{id === "settings" ? settingsInfo.desc : blurbs[id]}</p>
              </div>
              {id === "setup" && (
                <SetupPage
                  meetingId={draftNew ? null : selectedId}
                  rev={rev}
                  onUpdated={onUpdated}
                  onCreated={async (m) => {
                    setDraftNew(false);
                    await refresh(m.id);
                    onUpdated();
                  }}
                  sessionFor={sessionFor}
                  onSessionForChange={setSessionFor}
                  draftKey={draftKey}
                  onOpenSummary={async (meetingId) => {
                    setDraftNew(false);
                    await refresh(meetingId);
                    go("analyze");
                  }}
                  onManageSpeakers={() => {
                    go("settings");
                    pickSettings("speakers");
                  }}
                />
              )}
              {id === "recurring" && (
                <RecurringPage
                  rev={rev}
                  onUpdated={onUpdated}
                  onStartSession={(s) => {
                    startNewMeeting(s);
                    go("setup");
                  }}
                  onOpenSession={async (meetingId) => {
                    await refresh(meetingId);
                    go("analyze");
                  }}
                />
              )}
              {id === "transcript" && (
                <TranscriptPage
                  onCreated={async (m) => {
                    await refresh(m.id);
                    onUpdated();
                  }}
                />
              )}
              {id === "analyze" && (
                <AnalyzePage
                  meetingId={selectedId}
                  rev={rev}
                  onUpdated={onUpdated}
                  onMeetingSaved={() => refresh(selectedId)}
                  onOpenSettings={(section) => {
                    go("settings");
                    pickSettings(section);
                  }}
                />
              )}
              {id === "list" && <ListPage meetings={meetings} rev={rev} onDeleted={() => refresh()} />}
              {id === "settings" && (
                <SettingsPage section={settingsSection} rev={rev} onUpdated={onUpdated} onSelect={pickSettings} />
              )}
            </div>
          ))}
        </div>
        </div>
      </main>
    </div>
  );
}
