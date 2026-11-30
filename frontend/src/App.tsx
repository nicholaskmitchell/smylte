import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api, AuthError, HttpError, subscribe, type Subscription,
  type DashboardModule, type DisplayMode, type Settings, type TaskGroup, type TasksViewMode,
} from './api'
import { setErrorNotifier } from './util'
import { DataProvider } from './data'
import { FoldFollower } from './components/FoldFollower'
import { clearCache, setCacheUser, sweepOldVersions } from './cache'
import {
  applyDesign, applyTokens, cacheAppearance, ensureFonts, presetSlug, readCachedAppearance,
  resolve, sanitizeAppearance, syncThemeColor, type Appearance, type Mode,
} from './appearance'
import {
  DEFAULT_CALENDAR_FIT, isCalendarFit, nextCalendarFit, type CalendarFit,
} from './calendar'
import { sanitizeLayout } from './dashboard'
import {
  DEFAULT_LAYOUT, DEFAULT_TODAY_WIDE, cacheLayout, cacheSidebarCollapsed, cacheTodayWide,
  isLayout, isTodayWide, nextLayout, nextTodayWide, readCachedLayout,
  readCachedSidebarCollapsed, readCachedTodayWide, type Layout, type TodayWide,
} from './layout'
import { ShellProvider } from './shell'
import { AddActionProvider, useAddRegistry } from './addaction'
import { useIsMobile } from './hooks'
import { isSessionTtl, nextSessionTtl } from './session'
import {
  DEFAULT_TIME_FORMAT, isTimeFormat, nextTimeFormat, type TimeFormat,
} from './time'
import { sanitizeCapacityByWeekday } from './capacity'
import {
  DEFAULT_DIGEST_TIME, DEFAULT_EVENING_TIME, DEFAULT_EVENT_LEAD_MINUTES,
  DEFAULT_TASK_LEAD_MINUTES, isDigestTime, sanitizeEventLead, sanitizeTaskLead,
  sanitizeTriggers, type Trigger,
} from './notifications'
import { TimeFormatProvider } from './timeformat'
import { haptic, hostAccent, hostClock, markReady, onHostEnv } from './android'
import { applySystemAccent, readDeviceAccent, writeDeviceAccent } from './system-accent'
import {
  DEFAULT_TAB_ORDER, DEFAULT_TAB_START, TAB_LABELS, cacheCalView, cacheTab, fromStoredTab,
  isTab, readCachedCalView, readCachedTab, readLegacyCachedScheduling, resolveStartTab,
  sanitizeTabOrder, sanitizeTabStart, type CalView, type Tab, type TabStart,
} from './tabs'
import { Login } from './components/Login'
import { TasksView } from './components/TasksView'
import { CalendarView } from './components/CalendarView'
import { SchedulingView } from './components/SchedulingView'
import { CalendarViewTabs } from './components/CalendarViewTabs'
import { HomeView } from './components/HomeView'
import { TodayView, STALE_OVERDUE_DAYS, PLAN_ON_DUE_TODAY } from './components/TodayView'
import { FocusView } from './components/FocusView'
import { DEFAULT_FOCUS, sanitizeFocusSettings, type FocusSettings } from './focus'
import { isFloatWindow } from './desktop'
import { DEFAULT_LANGUAGE, deviceLanguage, isLanguage, type Language } from './lang'
import { I18nProvider } from './i18n'
import { translate } from './i18n/index'
import { AppearancePanel } from './components/AppearancePanel'
import { DiscardPrompt } from './components/DiscardPrompt'
import { isAskingToDiscard } from './layers'
import { SettingsMenu, type SettingsSection } from './components/SettingsMenu'
import { AppNav, TabBar } from './components/AppNav'
import { DisplayModeFrame } from './components/DisplayModeFrame'
import { readDisplayMode, writeDisplayMode } from './displaymode'
import { IconInk } from './components/Marks'

// 'offline' is NOT 'out'. A server that cannot be reached is not a session that
// has gone away — the rule `api.ts`'s SSE loop already states and enforces ("a
// server that is down is not a session that is gone, and signing a live session
// out on one 502 from the tunnel would be a worse bug than the one this fixes").
// Boot used to collapse the two, so any transport failure rendered the sign-in
// card over a perfectly valid cookie AND flipped `enabled` false, which put the
// disk mirror's last-known-good data out of reach from the very screen that had
// nothing else to show.
type Auth = 'loading' | 'in' | 'out' | 'offline'

const isFocusPath = (path: string) => path.replace(/\/+$/, '') === '/focus'

// How long boot waits for `/api/me` before calling it unreachable. A half-open
// socket neither resolves nor rejects, and this one call decides whether the app
// renders at all.
const BOOT_TIMEOUT_MS = 15_000

// How long the page must have been hidden before showing it again re-reads the
// account. A short alt-tab costs nothing; a lid closed over lunch does not.
const RESYNC_AFTER_HIDDEN_MS = 30_000

// The wake detector's tick, and the gap between two ticks that means the
// machine slept: timers do not run while it is suspended, so the first tick
// after it wakes finds the clock far ahead of the last one.
const WAKE_TICK_MS = 15_000
const WAKE_GAP_MS = 60_000

export function App() {
  const [auth, setAuth] = useState<Auth>('loading')
  const [user, setUser] = useState('')
  // Seeded from the boot cache so the app paints the tab it will settle on,
  // rather than flashing the default while the settings fetch is in flight.
  //
  // The fallback is DEFAULT_TAB_START, not the strip's first tab. Those were the
  // same value until Today took the head of the strip while Home stayed the tab
  // a fresh account opens on (see tabs.ts) — and seeding from the strip would
  // have painted Today for the length of the /api/settings round trip and then
  // yanked the view to Home, which is precisely the flash this seed exists to
  // remove. `isTab` narrows away the 'last' case, which names no tab to paint;
  // with nothing remembered "last" resolves to the strip's head anyway.
  // What the phone's coral add button does on each view (addaction.tsx).
  const adds = useAddRegistry()
  const [tab, setTab] = useState<Tab>(
    () => readCachedTab() ?? (isTab(DEFAULT_TAB_START) ? DEFAULT_TAB_START : DEFAULT_TAB_ORDER[0]))
  // Calendar's two views. A cache from before Scheduling folded into Calendar
  // left the retired tab behind, and that still means "open on Scheduling".
  // It is read once and written back as this device's view, so from then on it
  // is a choice like any other and the month can be picked over it.
  const [calView, setCalView] = useState<CalView>(() => {
    const cached = readCachedCalView()
    if (cached) return cached
    if (readLegacyCachedScheduling()) {
      cacheCalView('scheduling')
      return 'scheduling'
    }
    return 'month'
  })
  const changeCalView = useCallback((v: CalView) => {
    setCalView(v)
    cacheCalView(v)
  }, [])
  // Each view mounts its own switch, so picking a segment unmounts the button
  // that had focus. The flag tells the new switch to take focus back, for a
  // pick from the switch only: arriving on Calendar from the tab bar must not
  // move focus into it.
  const calViewFocus = useRef(false)
  const pickCalView = useCallback((v: CalView) => {
    if (v !== calView) calViewFocus.current = true
    changeCalView(v)
  }, [calView, changeCalView])
  const takeCalViewFocus = useCallback(() => {
    const f = calViewFocus.current
    calViewFocus.current = false
    return f
  }, [])
  const [tabOrder, setTabOrder] = useState<Tab[]>(DEFAULT_TAB_ORDER)
  const [startTab, setStartTab] = useState<TabStart>(DEFAULT_TAB_START)
  // A tab picked while settings were still loading wins over the stored choice —
  // nothing is more jarring than the view changing under a deliberate click.
  const tabTouched = useRef(false)
  // Whether the opening tab has been restored for this signed-in session. The
  // settings read re-runs on every `settings_updated`; the tab restore inside
  // it must not.
  const tabRestored = useRef(false)
  // Whether the account's layout has been applied for this signed-in session.
  // The first settings read applies it — that is the one that corrects a boot
  // cache another account left — and later reads only cache it for the next
  // load. The frame decides which tree mounts, so switching it under someone
  // remounts every view: an open task editor or a half-typed quick add would
  // go with it, because another device happened to change a preference.
  const layoutApplied = useRef(false)
  // PUTs issued and not yet settled. `pendingPatch` empties when the request is
  // ISSUED, so it alone cannot tell whether our own write has landed.
  const writesInFlight = useRef(0)
  // Every settings key this tab has written, in order, appended at the GESTURE.
  // The settings read snapshots its length before issuing and reads the tail
  // when it answers, so it knows which of the values it is holding the user has
  // since changed. An append-only list rather than a set because the question is
  // "since when", not "ever".
  const writeLog = useRef<string[]>([])
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || 'light')
  const [tasksView, setTasksView] = useState<TasksViewMode>('list')
  const [sideCollapsed, setSideCollapsed] = useState(() => readCachedSidebarCollapsed() ?? false)
  // The frame (see layout.ts). Seeded from the boot cache like the tab, and for
  // a stronger reason: the frame decides which tree mounts, so a first paint in
  // the wrong one would rebuild the whole screen when the settings read lands.
  const [layout, setLayout] = useState<Layout>(() => readCachedLayout() ?? DEFAULT_LAYOUT)
  // How Today uses a wide window (see layout.ts); cached for the same reason.
  const [todayWide, setTodayWide] = useState<TodayWide>(
    () => readCachedTodayWide() ?? DEFAULT_TODAY_WIDE)
  // The app sidebar's collections slot, which Tasks and Calendar portal their
  // lists and calendars into (see shell.tsx). State rather than a ref, because
  // the views have to re-render once it exists, and a ref landing does not
  // tell them.
  const [navSlot, setNavSlot] = useState<HTMLElement | null>(null)
  const isMobile = useIsMobile()
  const [hiddenCals, setHiddenCals] = useState<string[]>([])
  const [archivedCals, setArchivedCals] = useState<string[]>([])
  const [hiddenLists, setHiddenLists] = useState<string[]>([])
  const [taskGroups, setTaskGroups] = useState<TaskGroup[]>([])
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>([])
  const [collapsedTasks, setCollapsedTasks] = useState<string[]>([])
  // Whether this session's folds have come from the account. `FoldFollower`
  // waits for it: before, `collapsedTasks` is the empty default or the last
  // session's, and re-keying either would write it over the account.
  const [foldsLoaded, setFoldsLoaded] = useState(false)
  // Which session a settings read belongs to, bumped when one ends. A read
  // still in flight at sign-out answers into the next session otherwise, and
  // would apply the previous account's settings there (and its folds).
  const settingsSession = useRef(0)
  const [showCompleted, setShowCompleted] = useState(false)
  // Default true, matching the server's own default for an absent key: a
  // parent with nothing left in it is finished.
  const [autoCloseParents, setAutoCloseParents] = useState(true)
  // Seeded from `STALE_OVERDUE_DAYS`, which is where the number is argued for,
  // rather than retyped: three copies of one default is how the Overdue module
  // and the Today strip come to disagree about which rows are waiting.
  const [staleOverdue, setStaleOverdue] = useState(STALE_OVERDUE_DAYS)
  // Seeded from `PLAN_ON_DUE_TODAY` for the same reason as the line above: the
  // Today tab falls back to the same constant, so the shipped default is one
  // value rather than two that can drift apart.
  const [planOnDueToday, setPlanOnDueToday] = useState(PLAN_ON_DUE_TODAY)
  // Inside the Android client the seed is the phone's setting, so the first
  // frame already shows times the way the phone does. That works because
  // `hello` is synchronous and main.tsx calls it before the first render. The
  // account's choice replaces the seed when the settings read lands, and an
  // account with none is given the phone's value (see the read), so on the
  // common path nothing flips. Everywhere else `hostClock()` is null and the
  // seed is the default it always was.
  const [timeFormat, setTimeFormat] = useState<TimeFormat>(() => hostClock() ?? DEFAULT_TIME_FORMAT)
  // Set when the account holds a choice or this session made one: the toggle,
  // or the one write of the phone's value. Until then the Android display
  // follows the phone. It is a ref because the read's callback and the env
  // listener are closures made once. It is reset on sign-out, because the next
  // account answers for itself.
  const timeFormatChosen = useRef(false)
  const [language, setLanguage] = useState<Language>(DEFAULT_LANGUAGE)
  // App's own translator rather than `useT()`, because App is what RENDERS the
  // provider: a hook read here would see the default context, not the value one
  // line of JSX below it, and the top bar would stay English on a German
  // account. It owns `language` outright, so it needs no context to ask.
  const tr = useMemo(
    () => (key: string, vars?: Parameters<typeof translate>[2]) =>
      translate(language, key, vars),
    [language])
  // How long a day is expected to hold. Null is "never said", and it stays null
  // rather than defaulting to an assumed working day — see
  // `service._effective_capacity`, which every reader of this agrees with.
  const [dayCapacity, setDayCapacity] = useState<number | null>(null)
  const [dayCapacityByWeekday, setDayCapacityByWeekday] =
    useState<Record<string, number>>({})
  const [homeTz, setHomeTz] = useState('')     // '' = fall back to each link's zone
  // Notification rules. The override map is SPARSE — {} means every rule is at
  // its own default — so an untouched account and one that toggled a rule back
  // to its default are the same state, which is what makes adding a rule later
  // safe. See notifications.ts.
  const [notifyTriggers, setNotifyTriggers] =
    useState<Partial<Record<Trigger, boolean>>>({})
  const [notifyEnabled, setNotifyEnabled] = useState(false)
  // The token itself never comes back from the server (it is write-only over
  // HTTP), so what the UI holds is whether one is stored, and whether the
  // server's environment sets it (which Settings cannot change).
  const [notifyTokenSet, setNotifyTokenSet] = useState(false)
  // Read at call time by `changeNotifyToken`, which is `useCallback(..., [])`
  // and so cannot see the state: what to restore when its save fails.
  const notifyTokenSetRef = useRef(false)
  notifyTokenSetRef.current = notifyTokenSet
  const [notifyTokenEnv, setNotifyTokenEnv] = useState(false)
  const [notifyDigestTime, setNotifyDigestTime] = useState(DEFAULT_DIGEST_TIME)
  const [notifyEventLead, setNotifyEventLead] = useState(DEFAULT_EVENT_LEAD_MINUTES)
  const [notifyEveningTime, setNotifyEveningTime] = useState(DEFAULT_EVENING_TIME)
  const [notifyTaskLead, setNotifyTaskLead] = useState(DEFAULT_TASK_LEAD_MINUTES)
  // An allowlist, not a hidden-set: no task list is drawn on the calendar until
  // it is opted in (see the SettingsPatch comment for why this one is inverted).
  const [calTaskLists, setCalTaskLists] = useState<string[]>([])
  const [calShowDone, setCalShowDone] = useState(false)
  // Whether the month grid fits the pane or grows to its busiest day. Dynamic is
  // what the grid has always done, so an account that never chose keeps it.
  const [calFit, setCalFit] = useState<CalendarFit>(DEFAULT_CALENDAR_FIT)
  // How long a login lasts. Null means the deployment's own SMYLTE_SESSION_TTL,
  // which is what this used to be the only way to set.
  const [sessionTtl, setSessionTtl] = useState<number | null>(null)
  const [rev, setRev] = useState(0)
  // A THIRD counter, for the focus session alone. A clock transition publishes
  // `focus_updated` every few minutes for as long as a session runs, and
  // routing that through `rev` would refetch every list, task and calendar
  // window in every open tab each time — the request storm `settingsRev`
  // exists to keep preferences out of. FocusView re-reads the session on this
  // and the day on `rev`.
  const [focusRev, setFocusRev] = useState(0)
  // A FOURTH counter, for the email reader: its status and its pending
  // suggestions. Same reasoning as `focusRev` — the Suggested pane, the mail
  // settings and the Home Suggested module re-read on this and nothing else.
  const [mailRev, setMailRev] = useState(0)
  // A FIFTH, for share links: the Home Shares module re-reads on it. It exists
  // for the same reason as the others — a share is neither task data nor a
  // preference, and routing its events through `rev` would refetch everything.
  const [sharesRev, setSharesRev] = useState(0)
  // Whether the focus surface is up. Read off the URL, so /focus is a real
  // address — a second window (the desktop client's floating one, a follow-up)
  // can open it cold — and entered from Today by pushing that address, so the
  // back gesture leaves it. It lives INSIDE the authed shell rather than
  // branching in main.tsx the way /book and /display do, because those have no
  // session and this one has everything: theme, language, settings, the SSE
  // subscription. Both spellings, like the server route that serves it.
  const [focusOpen, setFocusOpen] = useState(() => isFocusPath(location.pathname))
  // This document is the desktop client's floating window. State rather than
  // a module constant so a test can vary it; read once, because the host
  // never navigates the window anywhere else.
  const [floating] = useState(() => isFloatWindow())
  // Display mode (see displaymode.ts): the desk unit's face this device shows
  // instead of the app, or null. Per device and read once at boot, so a tablet
  // left as a display comes back as one after a reload.
  const [displayMode, setDisplayMode] = useState<DisplayMode | null>(readDisplayMode)
  const [focus, setFocus] = useState<FocusSettings>(DEFAULT_FOCUS)
  // A SECOND revision counter, for settings alone. `rev` drives the task and
  // event refetch, and bumping it on a preference change is the request storm
  // the SSE handler's early return was added to stop — but dropping the event
  // outright left this tab holding whatever the settings blob said when it
  // loaded. See the SSE effect and `store.update_settings`' shallow merge.
  const [settingsRev, setSettingsRev] = useState(0)
  const [settingsOpen, setSettingsOpen] = useState(false)
  // Where the settings menu opens. Set by a layout switch, which remounts the
  // menu in the other frame (see SettingsMenu's `initialSection`), and by
  // `openSettingsAt` for Home's modules; the gear always opens it at the top.
  const [settingsAt, setSettingsAt] = useState<SettingsSection | undefined>()
  const toggleSettings = useCallback(() => {
    setSettingsAt(undefined)
    setSettingsOpen((o) => !o)
  }, [])
  // Bumped to remount the menu. `initialSection` is only read when the menu
  // mounts, so a jump from Home while Settings is already open at another
  // section would otherwise change a prop nothing looks at again.
  const [settingsKey, setSettingsKey] = useState(0)
  // A module on Home sending the owner to the section that holds the rest of
  // what it shows. Unlike the gear, this lands on a section, not the top.
  const openSettingsAt = useCallback((section: SettingsSection) => {
    setSettingsAt(section)
    setSettingsKey((k) => k + 1)
    setSettingsOpen(true)
  }, [])
  // What Home asks the Tasks pane to show when it opens. Cleared by the pane
  // once it has acted, so coming back to Tasks later does not reopen it.
  const [tasksAsk, setTasksAsk] = useState<'suggested' | null>(null)
  // Appearance is the one editor still opened over the app: it is a full token
  // workbench, not a row of settings. Tabs, connected apps and archived
  // calendars are sections inside the settings panel now.
  const [appearanceOpen, setAppearanceOpen] = useState(false)
  // Did the settings read FAIL? Not "has it succeeded" — the difference matters.
  // Gating on success also blocks a gesture racing the initial load, which turns
  // a millisecond window into a silently dropped preference and a confusing
  // toast: a new failure mode in place of the one being fixed. This is the
  // read-side twin of data.tsx's `listsOk`, narrowed to the case that actually
  // loses data. See `MERGED_SETTINGS` and `saveSettings` below.
  //
  // A ref, not state, because nothing renders from it and because half the
  // `change*` callbacks below are `useCallback(..., [])` — they capture the
  // FIRST `saveSettings` and hold it for the life of the app, so a value read
  // out of a closure would be the one from before the read ever finished. A ref
  // is read at call time and cannot go stale.
  const settingsFailed = useRef(false)
  // Seeded from the pre-paint cache so the editor opens showing what is already
  // on screen; the server overwrites it a moment later like every other setting.
  const [appearance, setAppearance] = useState<Appearance>(() => readCachedAppearance() ?? {})
  // The phone's wallpaper palette inside the Android client on Android 12 and
  // later, else null, which hides the switch. Followed through env events, so a
  // palette that changes without the window being rebuilt still repaints.
  const [wallpaperRamp, setWallpaperRamp] = useState<readonly string[] | null>(hostAccent)
  // This phone's switch for the wallpaper accent (system-accent.ts). Never part
  // of the account's settings, so it is never written by saveSettings.
  const [wallpaperAccent, setWallpaperAccent] = useState(readDeviceAccent)
  // NULL means "never arranged", `[]` means "deliberately empty", and they used
  // to be the same value. `HomeView` reads an empty array as "show the stock
  // five", which is right for a new account and wrong the moment the owner
  // removes their last module — Remove put five modules back on the board. One
  // value cannot answer both questions, so there are two.
  const [dashboard, setDashboard] = useState<DashboardModule[] | null>(null)
  // The calendar month, held here so returning to the Calendar tab lands where
  // you left it rather than snapping back to today.
  const [cursor, setCursor] = useState(() => {
    const n = new Date(); return new Date(n.getFullYear(), n.getMonth(), 1)
  })
  const [toast, setToast] = useState<string | null>(null)
  const toastTimer = useRef<ReturnType<typeof setTimeout>>()
  const settingsRef = useRef<HTMLDivElement>(null)
  const gearRef = useRef<HTMLButtonElement>(null)
  /** The tab strip and whichever tab is current. Only the second is read; the
   *  strip's ref is what makes the guard below cheap — no scrolling is attempted
   *  before the bar exists. */
  const tabsRef = useRef<HTMLDivElement>(null)
  const activeTabRef = useRef<HTMLButtonElement>(null)

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    // Every toast is a failure or a refusal (makeGuard, showNotice and the
    // settings writes below), so on a phone it is felt as one too. The host
    // plays it only just after a touch, so a failure that arrives on its own
    // stays silent. Outside the Android client this does nothing.
    haptic('reject')
    clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), 6000)
  }, [])

  // Keep the current tab visible in a strip that scrolls (phones — see the
  // markup below). Runs on every tab change AND on first paint, which is the
  // one that matters: a reload lands on the remembered tab, and if that tab
  // sits past the right edge the bar opens looking like Today is selected.
  //
  // Guarded on the strip actually overflowing, so this is inert on a desktop
  // where nothing scrolls — `scrollIntoView` on a non-scrolling parent can
  // still nudge an ancestor, and the bar has no business moving anything there.
  useEffect(() => {
    const strip = tabsRef.current
    const active = activeTabRef.current
    if (!strip || !active) return
    if (strip.scrollWidth <= strip.clientWidth) return
    active.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  // `layout` and `focusOpen` because the strip can MOUNT without either of the
  // others changing — switching to Classic, or leaving the focus surface — and
  // on a phone that is a strip opening scrolled to its start with the tab you
  // are on off its right edge.
  // `displayMode` for the same reason: leaving display mode mounts the strip.
  }, [tab, tabOrder, layout, focusOpen, displayMode])

  // Failed saves/deletes anywhere in the app surface here (see makeGuard).
  useEffect(() => {
    setErrorNotifier(showToast)
    return () => { setErrorNotifier(null); clearTimeout(toastTimer.current) }
  }, [showToast])

  // The document's own language, kept in step with the one the strings are in.
  // index.html ships `<html lang="en">` and nothing else ever wrote it, so a
  // German UI was announced with an English voice and hyphenated by English
  // rules (WCAG 3.1.1). The same choice the I18nProvider below makes: the
  // device's language while signed out, the account's once a session resolves.
  useEffect(() => {
    document.documentElement.lang = auth === 'out' ? deviceLanguage() : language
  }, [auth, language])

  // Bumped by the Retry button and by a recovery signal, to re-run boot.
  const [bootTry, setBootTry] = useState(0)
  const retryBoot = useCallback(() => setBootTry((n) => n + 1), [])

  useEffect(() => {
    // The cache is per-account and keyed by name, so a different user simply
    // misses rather than reading someone else's rows; clearing on a change is
    // quota hygiene. `setCacheUser` runs before `setAuth('in')` so the views —
    // which seed from the cache as they mount — never race it.
    sweepOldVersions()
    const ctl = new AbortController()
    const timer = setTimeout(() => ctl.abort(), BOOT_TIMEOUT_MS)
    let alive = true
    api.me(ctl.signal)
      .then((m) => {
        if (!alive) return
        setCacheUser(m.user); setUser(m.user); setAuth('in')
      })
      // BRANCHED on the error. `j()` produces `AuthError` only for a 401 — a
      // dropped connection rejects with a TypeError, a 5xx with HttpError, an
      // abort with AbortError — and all of them used to land in one
      // `catch(() => setAuth('out'))`.
      .catch((e) => {
        if (!alive) return
        setAuth(e instanceof AuthError ? 'out' : 'offline')
      })
      .finally(() => clearTimeout(timer))
    return () => { alive = false; ctl.abort(); clearTimeout(timer) }
  }, [bootTry])

  // Re-probe when the machine says it might work now, so a laptop that was shut
  // while offline is signed in by the time its owner looks at it rather than
  // waiting on a tap. Only while offline: `visibilitychange` fires constantly in
  // ordinary use and there is nothing to re-probe in any other state.
  useEffect(() => {
    if (auth !== 'offline') return
    const wake = () => {
      if (document.visibilityState === 'visible') retryBoot()
    }
    window.addEventListener('online', retryBoot)
    document.addEventListener('visibilitychange', wake)
    return () => {
      window.removeEventListener('online', retryBoot)
      document.removeEventListener('visibilitychange', wake)
    }
  }, [auth, retryBoot])

  // Inside the Android client the platform's splash screen stays up until the
  // first real view: signed in, the sign-in card, or offline over the saved
  // rows. Said once, the first time the sign-in check answers: the ref keeps a
  // later sign-in, sign-out or offline retry from counting as a start.
  // (StrictMode's extra run of this effect comes at mount, while auth is still
  // 'loading', so the first return handles it.) An effect rather than a frame
  // callback, because while the splash is held the window does not draw and
  // frames may not come.
  // A no-op in a browser and in the desktop clients.
  const saidReady = useRef(false)
  useEffect(() => {
    if (auth === 'loading' || saidReady.current) return
    saidReady.current = true
    markReady()
  }, [auth])

  const applyTheme = useCallback((next: string) => {
    document.documentElement.dataset.theme = next
    try { localStorage.setItem('smylte-theme', next) } catch { /* ignore */ }
    setTheme(next)
  }, [])

  // The immediate `follow()` catches an env event that arrived between the
  // first render and this effect. Outside the Android client this is a no-op.
  useEffect(() => {
    const follow = () => setWallpaperRamp(hostAccent())
    follow()
    return onHostEnv(follow)
  }, [])

  // The one place appearance reaches the DOM, by both of its routes. A shipped
  // preset is an attribute, because it is a whole alternative design and lives
  // in tokens.css; a saved theme is a sparse map of inline properties on <html>,
  // which wins over :root without replacing it. The two are mutually exclusive,
  // and clearing both restores the shipped design exactly. Re-runs on a
  // light/dark flip too, since either route carries a separate map per mode.
  // Inside the Android client, this phone's wallpaper accent is written last,
  // so it wins over both.
  useEffect(() => {
    const mode: Mode = theme === 'dark' ? 'dark' : 'light'
    applyDesign(document.documentElement, presetSlug(appearance?.active))
    const tokens = resolve(appearance, mode)
    applyTokens(document.documentElement, tokens)
    ensureFonts(tokens)
    // This phone's wallpaper accent, over the theme's: after applyTokens, which
    // has just cleared it, and before syncThemeColor, which reads only --bg.
    // Switched off, it is simply not written again.
    if (wallpaperAccent) applySystemAccent(document.documentElement, mode, wallpaperRamp)
    // Reads the resolved --bg back off the element, so it is correct whichever
    // route set it — hence last.
    syncThemeColor()
  }, [appearance, theme, wallpaperAccent, wallpaperRamp])

  // Settings are account-synced: once authenticated, the server is the source of
  // truth (localStorage is only the pre-paint cache to avoid a flash).
  useEffect(() => {
    // A sign-out clears the restore latch, so signing back in (which never
    // remounts this component) opens where the account says again.
    if (auth !== 'in') {
      tabRestored.current = false
      layoutApplied.current = false
      // The session's folds go with it, so an account that has none starts
      // with none rather than the previous one's (see `foldsLoaded`).
      settingsSession.current += 1
      setFoldsLoaded(false)
      setCollapsedTasks([])
      // The next account's clock is its own: one with none gets the phone's
      // value again, and one with a choice replaces this one's.
      timeFormatChosen.current = false
      // OFFLINE is a read that was never issued, and it has to arm the same
      // guard a read that failed does. The shell renders in full here — the
      // gear, every view, the Home board — over shipped defaults, and the
      // guard only ever flipped inside the read's `.catch`; a merge-class
      // gesture (move a tab, type a weekday capacity, drag a module) then PUT
      // a value built from those defaults over the account's real one the
      // moment the server was reachable again. Reset on the 'in' branch below,
      // which is the only path a successful read can arrive by.
      if (auth === 'offline') settingsFailed.current = true
      return
    }
    settingsFailed.current = false
    // Where the write log stands as this read is ISSUED. Anything appended
    // after this point is a preference the user changed while the read was in
    // flight, and applying the payload's value for it would revert their
    // gesture. See `keep` below.
    const writesBefore = writeLog.current.length
    const session = settingsSession.current
    api.getSettings()
      .then((s) => {
        if (session !== settingsSession.current) return
        setFoldsLoaded(true)
        // The generalisation of `tabTouched`. The read applied its whole
        // payload unconditionally, and the gear is clickable the instant
        // `/api/me` returns — the same commit that ISSUES this request — so the
        // entire read RTT was a window in which a gesture could be silently
        // undone. `get_settings` takes the backend's single global service lock,
        // which is also held across CalDAV round trips during a sync sweep, so
        // that window is seconds, not milliseconds.
        //
        // The author guarded exactly one field, `tabTouched` for the tab, and
        // left every other setter to clobber whatever the user had just chosen:
        // the row showed the account's old value, the account held the new one,
        // and nothing said so — after which the next gesture cycled from the
        // wrong value and, for an array preference, wrote the merged-wrong array
        // back.
        //
        // Keyed on WHEN, not on whether: only keys written between this
        // request being issued and its answer arriving are held back. A read
        // issued afterwards — every `settings_updated` refetch, which already
        // waits for our own PUT to land — carries the newer truth and is applied
        // in full, so another device's change still reaches a tab that has
        // touched the same preference.
        const touched = new Set(writeLog.current.slice(writesBefore))
        const keep = (k: keyof Settings) => !touched.has(k as string)

        if (keep('theme') && (s.theme === 'dark' || s.theme === 'light')) applyTheme(s.theme)
        const order = sanitizeTabOrder(s.tab_order)
        const start = sanitizeTabStart(s.start_tab)
        // Typed `unknown`: the Settings type no longer has the retired token,
        // but a stored blob (or an older client's write) still can.
        const storedStart: unknown = s.start_tab
        const storedLast: unknown = s.last_tab
        const legacyScheduling = storedStart === 'scheduling'
          || (storedStart === 'last' && storedLast === 'scheduling')
        if (keep('tab_order')) setTabOrder(order)
        if (keep('start_tab')) setStartTab(start)
        // Restoring the opening tab is a FIRST-LOAD action, not something to
        // redo on every read. This effect now re-runs on `settingsRev` too —
        // any settings write on any device — and `tabTouched` is false for a
        // tab the user simply has not switched, so without this latch a theme
        // change on the phone yanked the open desktop view to whatever tab the
        // account last recorded and `cacheTab` persisted the yank.
        if (!tabTouched.current && !tabRestored.current && keep('last_tab')) {
          tabRestored.current = true
          const opening = resolveStartTab(start, fromStoredTab(s.last_tab) ?? undefined, order)
          setTab(opening)
          cacheTab(opening)
          // Scheduling used to be a tab of its own, so a stored "scheduling"
          // (as the opening tab, or as the last one) now means Calendar's
          // Scheduling view; without this it would open on the month grid.
          // Only while this device has no Calendar view of its own: the
          // server keeps the old token until the opening tab is next saved,
          // and re-applying it on every load would undo picking the month.
          if (legacyScheduling && opening === 'calendar' && readCachedCalView() === null) {
            changeCalView('scheduling')
          }
        }
        if (keep('tasks_view')
          && (s.tasks_view === 'list' || s.tasks_view === 'day3' || s.tasks_view === 'week')) {
          setTasksView(s.tasks_view)
        }
        // Absent is a real answer for this key — the default frame — so it is
        // applied rather than skipped. The boot cache is per BROWSER, not per
        // account, and a second account signing in here must not keep drawing
        // the first one's Classic because its own blob says nothing.
        if (keep('layout')) {
          const l = isLayout(s.layout) ? s.layout : DEFAULT_LAYOUT
          cacheLayout(l)
          if (!layoutApplied.current) {
            layoutApplied.current = true
            setLayout(l)
          }
        }
        // Cached beside the layout, and for its reason: under the sidebar
        // layout this flag is the width of the whole frame, so an uncached
        // `false` painted the full column and then folded it 184px when this
        // read landed. Absent is `false`, applied, like `layout` above.
        if (keep('sidebar_collapsed')) {
          const folded = s.sidebar_collapsed === true
          setSideCollapsed(folded)
          cacheSidebarCollapsed(folded)
        }
        // Absent is a real answer here too (the split), so it is applied on
        // every read rather than latched like `layout`: the toggle is
        // `nextTodayWide(current)`, which is why the key is in MERGED_SETTINGS.
        if (keep('today_wide')) {
          const w = isTodayWide(s.today_wide) ? s.today_wide : DEFAULT_TODAY_WIDE
          cacheTodayWide(w)
          setTodayWide(w)
        }
        if (keep('hidden_calendars') && Array.isArray(s.hidden_calendars)) {
          setHiddenCals(s.hidden_calendars.filter((x) => typeof x === 'string'))
        }
        if (keep('archived_calendars') && Array.isArray(s.archived_calendars)) {
          setArchivedCals(s.archived_calendars.filter((x) => typeof x === 'string'))
        }
        if (keep('hidden_lists') && Array.isArray(s.hidden_lists)) {
          setHiddenLists(s.hidden_lists.filter((x) => typeof x === 'string'))
        }
        if (keep('task_groups') && Array.isArray(s.task_groups)) {
          // Defend against a malformed blob (hand-edited settings, an old
          // schema): keep only well-formed groups with a real id and name.
          setTaskGroups(s.task_groups.filter((g): g is TaskGroup =>
            !!g && typeof g.id === 'string' && typeof g.name === 'string' &&
            Array.isArray(g.lists)).map((g) => ({
              id: g.id, name: g.name, lists: g.lists.filter((x) => typeof x === 'string'),
            })))
        }
        if (keep('collapsed_groups') && Array.isArray(s.collapsed_groups)) {
          setCollapsedGroups(s.collapsed_groups.filter((x) => typeof x === 'string'))
        }
        if (keep('collapsed_tasks') && Array.isArray(s.collapsed_tasks)) {
          setCollapsedTasks(s.collapsed_tasks.filter((x) => typeof x === 'string'))
        }
        if (keep('auto_close_parents') && typeof s.auto_close_parents === 'boolean') {
          setAutoCloseParents(s.auto_close_parents)
        }
        // Guarded like every other number read out of the blob, which is
        // hand-editable: finite, whole, and inside the bounds the server takes.
        if (keep('stale_overdue_days') && typeof s.stale_overdue_days === 'number'
            && Number.isFinite(s.stale_overdue_days)
            && s.stale_overdue_days >= 0 && s.stale_overdue_days <= 90) {
          setStaleOverdue(Math.round(s.stale_overdue_days))
        }
        if (keep('plan_on_due_today') && typeof s.plan_on_due_today === 'boolean') {
          setPlanOnDueToday(s.plan_on_due_today)
        }
        if (keep('show_completed_tasks') && typeof s.show_completed_tasks === 'boolean') {
          setShowCompleted(s.show_completed_tasks)
        }
        // An account that has chosen gets its choice. One that never has (the
        // key is absent or junk) gets the phone's setting inside the Android
        // client, and that setting is saved, once, so that what the server
        // formats agrees with the app: the server writes reminders, the digest
        // and the wall displays, and falls back to 12-hour for an account with
        // none.
        //
        // Only under `keep`: a toggle made while this read was in flight is an
        // explicit choice that this payload predates, and reading its "none" as
        // an invitation would put the phone's value over it.
        //
        // Not after a failed read: `saveSettings` would hold the write back and
        // tell the user a change of theirs was not saved, when they made none.
        // A later read that succeeds tries again.
        //
        // The settings API has no "only if absent" write, so a toggle made on
        // another device during this one round trip, on an account that has
        // never chosen, would be overwritten. That can happen once per account,
        // and a toggle puts it right.
        //
        // `saveSettings` is declared further down. This callback runs long
        // after the render that declares it, and it stays out of this effect's
        // dependency list, where reading it during render would come before its
        // declaration.
        //
        // Outside Android `hostClock()` is null, so this does nothing there.
        if (keep('time_format')) {
          if (isTimeFormat(s.time_format)) {
            timeFormatChosen.current = true
            setTimeFormat(s.time_format)
          } else if (!timeFormatChosen.current) {
            const device = hostClock()
            if (device) {
              setTimeFormat(device)
              if (!settingsFailed.current) {
                timeFormatChosen.current = true
                saveSettings({ time_format: device })
              }
            }
          }
        }
        if (keep('language') && isLanguage(s.language)) setLanguage(s.language)
        // Treated as hand-edited, like every other settings value here. A
        // non-number default is dropped to null rather than coerced: a capacity
        // read out of junk would be a number nobody gave, which is the one
        // thing this feature must not produce.
        // A negative stored value is the CLEAR sentinel at rest, and reads back
        // as "never said" — the same answer the server's resolution gives it.
        // These two are the reason `keep` is a predicate rather than a filter
        // over the payload: they are the only setters here that run
        // UNCONDITIONALLY, so a stripped key would not be skipped — it would be
        // applied as `undefined` and read back as "never said".
        if (keep('day_capacity_minutes')) {
          setDayCapacity(
            typeof s.day_capacity_minutes === 'number'
              && Number.isFinite(s.day_capacity_minutes)
              && s.day_capacity_minutes >= 0
              ? s.day_capacity_minutes
              : null)
        }
        if (keep('day_capacity_by_weekday')) {
          setDayCapacityByWeekday(sanitizeCapacityByWeekday(s.day_capacity_by_weekday))
        }
        // Eight keys read as one value, and held back as one: a gesture on any
        // of them while this read was in flight keeps the whole group local
        // until the next `settings_updated` refetch, which carries the newer
        // truth in full. Simpler than merging key by key, and the window is
        // one round trip.
        if (FOCUS_SETTING_KEYS.every(keep)) setFocus(sanitizeFocusSettings(s))
        if (keep('home_timezone') && typeof s.home_timezone === 'string') setHomeTz(s.home_timezone)
        // Re-validated on the way in, like every other value off the wire: the
        // settings blob is one hand-editable JSON document, and an unknown rule
        // name in it must be dropped rather than rendered as a row nothing can
        // turn off.
        if (keep('notifications_enabled') && typeof s.notifications_enabled === 'boolean') {
          setNotifyEnabled(s.notifications_enabled)
        }
        // Guarded like everything else. These two are DERIVED by the server
        // rather than typed here, which is why they looked exempt — but pasting
        // a token sets the first optimistically, so a read already in flight
        // would land afterwards and put the row back to "no token" a moment
        // after one was pasted. `changeNotifyToken` logs it for exactly this.
        if (keep('notify_signal_token_set')) {
          setNotifyTokenSet(s.notify_signal_token_set === true)
        }
        if (keep('notify_signal_token_env')) {
          setNotifyTokenEnv(s.notify_signal_token_env === true)
        }
        if (keep('notify_triggers')) setNotifyTriggers(sanitizeTriggers(s.notify_triggers))
        if (keep('notify_digest_time') && isDigestTime(s.notify_digest_time)) {
          setNotifyDigestTime(s.notify_digest_time)
        }
        if (keep('notify_event_lead_minutes')
            && typeof s.notify_event_lead_minutes === 'number') {
          setNotifyEventLead(sanitizeEventLead(s.notify_event_lead_minutes))
        }
        if (keep('notify_evening_time') && isDigestTime(s.notify_evening_time)) {
          setNotifyEveningTime(s.notify_evening_time)
        }
        if (keep('notify_task_lead_minutes')
            && typeof s.notify_task_lead_minutes === 'number') {
          setNotifyTaskLead(sanitizeTaskLead(s.notify_task_lead_minutes))
        }
        if (keep('calendar_task_lists') && Array.isArray(s.calendar_task_lists)) {
          setCalTaskLists(s.calendar_task_lists.filter((x) => typeof x === 'string'))
        }
        if (keep('calendar_show_done_tasks') && typeof s.calendar_show_done_tasks === 'boolean') {
          setCalShowDone(s.calendar_show_done_tasks)
        }
        if (keep('calendar_fit') && isCalendarFit(s.calendar_fit)) setCalFit(s.calendar_fit)
        if (keep('session_ttl_s') && isSessionTtl(s.session_ttl_s)) setSessionTtl(s.session_ttl_s)
        // Both blobs are re-validated here rather than trusted: they are the
        // two settings a user can hand-edit or import a file into, and an
        // unknown token or a garbage grid cell should degrade to the default
        // instead of reaching the CSSOM or the layout engine.
        if (keep('appearance') && s.appearance) {
          const clean = sanitizeAppearance(s.appearance)
          setAppearance(clean)
          cacheAppearance(clean)
        }
        // Only when the KEY is present. An account that has never arranged
        // anything has no `dashboard` in its settings at all, and that absence
        // is what `null` records — so a settings read must not turn it into an
        // empty array on its way past.
        if (keep('dashboard') && Array.isArray(s.dashboard)) setDashboard(sanitizeLayout(s.dashboard))
      })
      .catch((e) => {
        if (session !== settingsSession.current) return
        // The old handler was a bare `.catch(() => {})` with a comment saying it
        // keeps the locally-cached theme and appearance. True of those two — they
        // have a localStorage mirror — and of nothing else. The other eleven
        // preferences sat at their shipped defaults with no toast, no error
        // state and no retry (this effect re-runs on an `auth` transition only;
        // a `rev` bump does not re-run it), and the user had no way to tell.
        //
        // `settingsOk` stays false, which is what actually stops the loss; the
        // toast is so the user knows why a preference will not stick, and the
        // AuthError branch matches what the WRITE path already does — a tab open
        // past its session TTL used to keep accepting preference changes.
        if (e instanceof AuthError) { setAuth('out'); return }
        settingsFailed.current = true
        showToast(tr('app.settingsLoadFailed'))
      })
  }, [auth, settingsRev, applyTheme, showToast, tr])

  // Every UI preference is written the same way, so the failure handling lives
  // in one place. These used to be `.catch(() => {})` — which swallowed an
  // AuthError just as happily as a dropped connection, so a tab open past the
  // session TTL kept accepting preference changes, never fell back to the login
  // form, and lost every one of them on the next reload with no explanation.
  // A 422 (a layout the server's bounds reject) vanished the same way.
  // The preferences whose value is COMPUTED FROM STATE THE READ WAS SUPPOSED TO
  // POPULATE. Those are the ones a failed read turns into a delete: the local
  // state is the shipped default, so the first gesture PUTs it over whatever the
  // account had.
  //
  // The predicate used to be "is it a merge with an array we hold", which let
  // three through that belong here:
  //
  //  * `session_ttl_s` CYCLES. `nextSessionTtl` is read-modify-write over
  //    exactly the state that failed to load: with the read broken the panel
  //    reads "7 days" whatever the account holds, and one click PUTs 30 — a 30x
  //    lengthening of the field app.py calls out as security-relevant, from a
  //    label that was already lying.
  //  * `home_timezone` toggles the same way, and it decides where floating
  //    events land in the public booking page's busy set.
  //  * `appearance` was excused as having a localStorage mirror — but
  //    `cacheAppearance` REMOVES that mirror whenever no theme is active. An
  //    account with saved themes and none active therefore starts from `{}`, and
  //    picking a theme emits `{active: id}` with no `themes` key.
  //    `update_settings` does a shallow `current.update(patch)`, so that one PUT
  //    destroys the whole theme collection.
  //
  // "Scalar" was never the question. Read-modify-write is — and the rule is
  // applied to the CLASS, not to the three the review happened to name. Every
  // remaining toggle here is `next = !current` or `nextX(current)` over state
  // this same read populates, so each one turns a failed read into a silent
  // flip to the opposite of what the account holds: the row shows the shipped
  // default, the user presses it once expecting to change what they see, and
  // the account's real value is overwritten by the negation of a lie.
  //
  // `start_tab` and `tasks_view` are NOT here on purpose: both carry the value
  // just chosen from a picker, so what is written is what the user asked for
  // whether or not the read landed.
  const MERGED_SETTINGS = [
    'hidden_calendars', 'archived_calendars', 'hidden_lists', 'task_groups',
    'collapsed_groups', 'collapsed_tasks', 'dashboard', 'calendar_task_lists',
    'tab_order', 'session_ttl_s', 'home_timezone', 'appearance',
    'sidebar_collapsed', 'today_wide', 'show_completed_tasks', 'auto_close_parents',
    'calendar_show_done_tasks', 'plan_on_due_today',
    'calendar_fit', 'time_format', 'language',
    // The trigger map is READ-MODIFY-WRITE — one toggle rebuilds the whole
    // object — so writing it after a failed read would replace the account's
    // real overrides with one built from `{}`, silently re-enabling every rule
    // they had turned off. The digest time and the lead are NOT here: each
    // carries the value just entered in a field, so what is written is what was
    // asked for whether or not the read landed.
    'notify_triggers',
    // A toggle and a text field the user types into. Both are single-value
    // writes, so they are NOT read-modify-write — but a late read landing
    // after either was changed would still revert the gesture, which is what
    // `keep` guards on the read side; they stay out of this list for the same
    // reason `day_capacity_minutes` does.

    // The per-weekday map is READ-MODIFY-WRITE: the section rebuilds the whole
    // object to change one weekday, and `store.update_settings` merges
    // shallowly — so writing it after a failed read would replace the account's
    // real map with one built from the empty default. `day_capacity_minutes` is
    // deliberately NOT here, for the same reason `start_tab` is not: it carries
    // the value just typed into a field, so what is written is what was asked
    // for whether or not the read landed.
    'day_capacity_by_weekday',
  ] as const

  const FOCUS_SETTING_KEYS = [
    'focus_interval_minutes', 'focus_break_minutes', 'focus_long_break_minutes',
    'focus_long_break_every', 'focus_auto_continue', 'focus_cap_default',
    'focus_chime', 'focus_notify',
  ] as const

  const changeFocus = useCallback((patch: Partial<FocusSettings>) => {
    setFocus((cur) => ({ ...cur, ...patch }))
    const out: Settings = {}
    if (patch.interval !== undefined) out.focus_interval_minutes = patch.interval
    if (patch.brk !== undefined) out.focus_break_minutes = patch.brk
    if (patch.longBrk !== undefined) out.focus_long_break_minutes = patch.longBrk
    if (patch.longEvery !== undefined) out.focus_long_break_every = patch.longEvery
    if (patch.autoContinue !== undefined) out.focus_auto_continue = patch.autoContinue
    if (patch.capDefault !== undefined) out.focus_cap_default = patch.capDefault
    if (patch.chime !== undefined) out.focus_chime = patch.chime
    if (patch.notify !== undefined) out.focus_notify = patch.notify
    if (Object.keys(out).length) saveSettings(out)
  }, [])

  // The translator, read at CALL time. `saveSettings` is captured once by the
  // `useCallback(..., [])` change handlers below and held for the life of the
  // app — the same reason `settingsFailed` is a ref — and `language` is the
  // default until the settings read lands, so a `tr` closed over here was
  // `translate('en', …)` for good: a German account saw its save-failure toast
  // in English. A ref cannot go stale.
  const trRef = useRef(tr)
  trRef.current = tr

  // Resolves true when the write landed and false when it did not (held back,
  // refused or unreachable), for the one caller that has to undo an optimistic
  // change — `changeNotifyToken`. Every other caller ignores it.
  const saveSettings = useCallback((patch: Settings): Promise<boolean> => {
    writeLog.current.push(...Object.keys(patch))
    if (settingsFailed.current) {
      const held = MERGED_SETTINGS.filter((k) => k in patch)
      if (held.length) {
        patch = Object.fromEntries(
          Object.entries(patch).filter(([k]) => !held.includes(k as never))) as Settings
        showToast(trRef.current('app.settingsNotLoaded'))
      }
      if (!Object.keys(patch).length) return Promise.resolve(false)
    }
    // Counted, not flagged: two gestures can be in flight at once (an
    // immediate `saveSettings` alongside a debounced one), and the refetch
    // guard below must wait for the LAST of them.
    writesInFlight.current += 1
    return api.putSettings(patch).then(() => true, (e) => {
      if (e instanceof AuthError) { setAuth('out'); return false }
      // Offline is the ordinary case and the local state stands in fine; a
      // rejection from a server we *did* reach is what the user needs to know.
      // The server's own words ride along untranslated — see i18n/index.ts on
      // why server text is out of scope — inside a sentence that is not.
      if (e instanceof HttpError) {
        showToast(trRef.current('app.settingsSaveFailed', { error: e.message }))
      }
      return false
    }).finally(() => { writesInFlight.current -= 1 })
  }, [showToast])

  // The settings a repeated gesture writes: an appearance slider fires onChange
  // on every step (a drag across one range is up to 56 of them), a dashboard
  // drag on every grid cell crossed, and folding a run of subtask trees is one
  // gesture as far as the user is concerned. Paint locally at once, but let the
  // write settle on the trailing edge, so one gesture is one PUT.
  //
  // Patches accumulate rather than replace one another. They used to replace,
  // which was harmless while only two continuous gestures existed (you cannot
  // drag an appearance slider and the dashboard at once) but silently dropped
  // the earlier of any two *different* preferences written inside the window.
  const saveTimer = useRef<ReturnType<typeof setTimeout>>()
  const pendingPatch = useRef<Settings>({})
  const saveSettingsSoon = useCallback((patch: Settings) => {
    // Noted HERE, at the gesture, not 400ms later when the PUT goes out: a
    // slider drag that starts inside a slow read's flight has already changed
    // what the user is looking at. (The eventual `saveSettings` notes the same
    // keys again; by then any refetch is already held off by `writesInFlight`,
    // so the repeat cannot suppress another device's value.)
    writeLog.current.push(...Object.keys(patch))
    pendingPatch.current = { ...pendingPatch.current, ...patch }
    clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(() => {
      const next = pendingPatch.current
      pendingPatch.current = {}
      saveSettings(next)
    }, 400)
  }, [saveSettings])
  useEffect(() => () => clearTimeout(saveTimer.current), [])

  // Appearance is account-synced like the rest, plus mirrored to localStorage
  // for the pre-paint script in index.html (which runs before this bundle).
  const changeAppearance = useCallback((next: Appearance) => {
    setAppearance(next)
    cacheAppearance(next)
    saveSettingsSoon({ appearance: next })
  }, [saveSettingsSoon])

  // Per device: stored on this phone and never in the settings write.
  const changeWallpaperAccent = useCallback((on: boolean) => {
    writeDeviceAccent(on)
    setWallpaperAccent(on)
  }, [])

  const changeDashboard = useCallback((next: DashboardModule[]) => {
    setDashboard(next)
    saveSettingsSoon({ dashboard: next })
  }, [saveSettingsSoon])

  // Switching tabs only touches the server while the app is set to reopen where
  // the user left off — a fixed start tab has nothing to remember.
  const changeTab = useCallback((next: Tab) => {
    tabTouched.current = true
    setTab(next)
    if (startTab !== 'last') return
    cacheTab(next)
    saveSettings({ last_tab: next })
  }, [startTab])

  // Home's Suggested module hands the owner to the pane that edits what it can
  // only approve or dismiss.
  const openSuggested = useCallback(() => {
    setTasksAsk('suggested')
    changeTab('tasks')
  }, [changeTab])

  const changeTabOrder = useCallback((next: Tab[]) => {
    setTabOrder(next)
    saveSettings({ tab_order: next })
  }, [])

  // In and out of the focus surface. Entering PUSHES, so the browser's own back
  // gesture is the way out and a reload lands where it was; leaving pops that
  // entry when it is ours, and otherwise (a cold load of /focus) replaces it, so
  // Back never bounces the owner into the surface they just left.
  const enterFocus = useCallback(() => {
    history.pushState({ focus: true }, '', '/focus')
    setFocusOpen(true)
  }, [])
  const leaveFocus = useCallback(() => {
    if ((history.state as { focus?: boolean } | null)?.focus) { history.back(); return }
    history.replaceState(null, '', '/')
    setFocusOpen(false)
  }, [])
  useEffect(() => {
    const onPop = () => setFocusOpen(isFocusPath(location.pathname))
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const changeStartTab = useCallback((next: TabStart) => {
    setStartTab(next)
    // Keep the boot cache honest straight away: "last" means the current tab,
    // anything else means itself.
    cacheTab(next === 'last' ? tab : next)
    saveSettings({ start_tab: next, ...(next === 'last' ? { last_tab: tab } : {}) })
  }, [tab])

  const changeTasksView = useCallback((v: TasksViewMode) => {
    setTasksView(v)
    saveSettings({ tasks_view: v })
  }, [])

  // Into display mode on the month, the face most people hang one for; the
  // bar in its corner switches to the others. Out of it onto the app as it
  // was, on the view that was open before.
  const enterDisplayMode = useCallback(() => {
    writeDisplayMode('calendar')
    setDisplayMode('calendar')
    setSettingsOpen(false)
  }, [])
  const changeDisplayMode = useCallback((next: DisplayMode) => {
    writeDisplayMode(next)
    setDisplayMode(next)
  }, [])
  const leaveDisplayMode = useCallback(() => {
    writeDisplayMode(null)
    setDisplayMode(null)
  }, [])

  const toggleSide = useCallback(() => {
    const next = !sideCollapsed
    setSideCollapsed(next)
    cacheSidebarCollapsed(next)
    saveSettings({ sidebar_collapsed: next })
  }, [sideCollapsed])

  // Two frames, so the row cycles like the clock. Not in MERGED_SETTINGS, with
  // `start_tab` and `tasks_view`, and for their reason rather than the class
  // rule above it: the value written is the frame the user watches the app
  // switch into, so it is what they asked for whether or not the read landed.
  // The screen cannot misreport which frame it is drawn in.
  const toggleLayout = useCallback(() => {
    const next = nextLayout(layout)
    setLayout(next)
    cacheLayout(next)
    setSettingsAt('appearance')
    saveSettings({ layout: next })
  }, [layout])

  // Two arrangements, so the row cycles like the layout. Unlike the layout it
  // IS in MERGED_SETTINGS: it cycles over state the settings read populates,
  // so a failed read must not let one press write the opposite of a lie.
  const toggleTodayWide = useCallback(() => {
    const next = nextTodayWide(todayWide)
    setTodayWide(next)
    cacheTodayWide(next)
    saveSettings({ today_wide: next })
  }, [todayWide])

  // Per-calendar visibility follows the account like the other prefs above.
  const changeHiddenCals = useCallback((next: string[]) => {
    setHiddenCals(next)
    saveSettings({ hidden_calendars: next })
  }, [])

  // Archived calendars follow the account too. Archive/restore is just a write
  // to this list — the CalDAV collection is never touched.
  const changeArchivedCals = useCallback((next: string[]) => {
    setArchivedCals(next)
    saveSettings({ archived_calendars: next })
  }, [])

  // Tasks-side sidebar prefs — hidden lists (combined-view visibility), the
  // group definitions, and which groups are collapsed. All account-synced like
  // the calendar prefs above; none of them touch the CalDAV collections.
  const changeHiddenLists = useCallback((next: string[]) => {
    setHiddenLists(next)
    saveSettings({ hidden_lists: next })
  }, [])
  const changeTaskGroups = useCallback((next: TaskGroup[]) => {
    setTaskGroups(next)
    saveSettings({ task_groups: next })
  }, [])
  const changeCollapsedGroups = useCallback((next: string[]) => {
    setCollapsedGroups(next)
    saveSettings({ collapsed_groups: next })
  }, [])
  // Which subtask trees are folded away. Follows the account like the rest, and
  // is written on the trailing edge because collapsing several in a row is one
  // gesture as far as the user is concerned.
  const changeCollapsedTasks = useCallback((next: string[]) => {
    setCollapsedTasks(next)
    saveSettingsSoon({ collapsed_tasks: next })
  }, [saveSettingsSoon])

  // Session length. The server keeps the same allowlist and refuses anything
  // else, so this cycles rather than offering a free field. Written straight
  // through, not debounced — one click is one decision.
  const cycleSessionTtl = useCallback(() => {
    const next = nextSessionTtl(sessionTtl)
    setSessionTtl(next)
    saveSettings({ session_ttl_s: next })
  }, [sessionTtl])

  // Whether completed tasks show inline in the main view. Hidden by default; the
  // sidebar's "View completed" button always works regardless of this choice.
  const toggleShowCompleted = useCallback(() => {
    const next = !showCompleted
    setShowCompleted(next)
    saveSettings({ show_completed_tasks: next })
  }, [showCompleted])

  // Whether ticking the last step of a checklist closes the task it is a step
  // of. On by default, and switchable because it is the one preference here
  // that writes to the calendar server on the owner's behalf — the close is a
  // real completion, visible in their other CalDAV clients.
  const toggleAutoCloseParents = useCallback(() => {
    const next = !autoCloseParents
    setAutoCloseParents(next)
    saveSettings({ auto_close_parents: next })
  }, [autoCloseParents])

  // How many days late is late enough to be asked about. A value the owner
  // typed rather than a toggle, so it is NOT in MERGED_SETTINGS: it carries its
  // own new value rather than reading the old one.
  const changeStaleOverdue = useCallback((next: number) => {
    setStaleOverdue(next)
    saveSettings({ stale_overdue_days: next })
  }, [])

  // Whether answering an overdue task with today also puts it on today's plan.
  // A toggle, so it IS in MERGED_SETTINGS: it writes `!current` over state this
  // same read populates, and a failed read would turn the press into a flip to
  // the opposite of what the account holds.
  const togglePlanOnDueToday = useCallback(() => {
    const next = !planOnDueToday
    setPlanOnDueToday(next)
    saveSettings({ plan_on_due_today: next })
  }, [planOnDueToday])

  const changeCalTaskLists = useCallback((next: string[]) => {
    setCalTaskLists(next)
    saveSettings({ calendar_task_lists: next })
  }, [])

  const toggleCalShowDone = useCallback(() => {
    const next = !calShowDone
    setCalShowDone(next)
    saveSettings({ calendar_show_done_tasks: next })
  }, [calShowDone])

  // Fixed or dynamic month grid. Two values, so the row cycles like the clock.
  const toggleCalFit = useCallback(() => {
    const next = nextCalendarFit(calFit)
    setCalFit(next)
    saveSettings({ calendar_fit: next })
  }, [calFit])

  // The zone this account authors times in. It exists for the scheduling links:
  // the app writes non-all-day events as floating local wall time, which names
  // no instant on its own, so the busy-set behind a public booking page has to
  // be told which clock they were written on. Unset, it falls back to the
  // link's own zone — which is a per-link field that may be anywhere, and when
  // the two differed the owner's real appointments were offered as free time.
  //
  // A cycle rather than a picker: the answer is almost always "wherever I am",
  // and a 400-entry zone list for a setting most accounts never need is a worse
  // trade than one button that adopts this device's zone.
  const toggleHomeTz = useCallback(() => {
    const next = homeTz ? '' : Intl.DateTimeFormat().resolvedOptions().timeZone
    setHomeTz(next)
    saveSettings({ home_timezone: next })
  }, [homeTz])

  const changeNotifyEnabled = useCallback((next: boolean) => {
    setNotifyEnabled(next)
    saveSettings({ notifications_enabled: next })
  }, [])

  const changeNotifyToken = useCallback((next: string) => {
    // Optimistic, like every other write here — but on the DERIVED flags, since
    // the token itself is never held locally. An empty string is the explicit
    // Remove, not an accidentally cleared field: the section only calls this
    // with '' from its own Remove control.
    const was = notifyTokenSetRef.current
    notifyTokenSetRef.current = !!next
    setNotifyTokenSet(!!next)
    // The write log is keyed on what the PATCH carries, and the patch carries
    // the token — but what this gesture changed on screen is the derived flag,
    // and it is what a read in flight would revert. Logged by hand because its
    // local value has no key of its own on the wire.
    writeLog.current.push('notify_signal_token_set')
    // A refused or unreachable save must not leave the row reading "set" (or
    // "not set") for a token the server never took: put the old value back.
    void saveSettings({ notify_signal_token: next }).then((saved) => {
      if (saved) return
      notifyTokenSetRef.current = was
      setNotifyTokenSet(was)
    })
  }, [])

  const changeNotifyTriggers = useCallback((next: Partial<Record<Trigger, boolean>>) => {
    setNotifyTriggers(next)
    saveSettings({ notify_triggers: next })
  }, [])

  const changeNotifyDigestTime = useCallback((next: string) => {
    // The section only commits a well-formed HH:MM, and the guard is repeated
    // here because the server REJECTS a malformed one rather than filtering it:
    // a bad value would 422 the PUT and take the theme with it.
    if (!isDigestTime(next)) return
    setNotifyDigestTime(next)
    saveSettings({ notify_digest_time: next })
  }, [])

  const changeNotifyEveningTime = useCallback((next: string) => {
    if (!isDigestTime(next)) return
    setNotifyEveningTime(next)
    saveSettings({ notify_evening_time: next })
  }, [])

  const changeNotifyTaskLead = useCallback((next: number) => {
    const clean = sanitizeTaskLead(next)
    setNotifyTaskLead(clean)
    saveSettingsSoon({ notify_task_lead_minutes: clean })
  }, [])

  const changeNotifyEventLead = useCallback((next: number) => {
    const clean = sanitizeEventLead(next)
    setNotifyEventLead(clean)
    saveSettingsSoon({ notify_event_lead_minutes: clean })
  }, [])

  // 12- or 24-hour clock. Two values, so the row cycles like the theme rather
  // than offering a picker.
  const changeDayCapacity = useCallback((next: number | null) => {
    setDayCapacity(next)
    // -1 CLEARS, the same sentinel this feature uses on every other surface.
    // It is needed here specifically because `store.update_settings` merges
    // shallowly and SKIPS None — so sending null would leave the old value in
    // place and the owner could never get back to "never said" once they had
    // said something. 0 cannot be the clear: "I do not work today" is a real
    // capacity, and the whole point of the null case is that it is different
    // from a zero-length day.
    saveSettings({ day_capacity_minutes: next ?? -1 })
  }, [])

  const changeDayCapacityByWeekday = useCallback((next: Record<string, number>) => {
    setDayCapacityByWeekday(next)
    saveSettings({ day_capacity_by_weekday: next })
  }, [])

  const toggleTimeFormat = useCallback(() => {
    const next = nextTimeFormat(timeFormat)
    // An explicit choice. From here the phone's setting no longer applies, and
    // no read that predates it may replace it.
    timeFormatChosen.current = true
    setTimeFormat(next)
    saveSettings({ time_format: next })
  }, [timeFormat])

  // The phone's setting can change while Smylte is in the background. The host
  // re-reads it on resume and on a configuration change, such as the locale.
  // It applies only while nothing is settled: before the account has answered,
  // or after a read that failed. Nothing is written here; the read does that,
  // once. The immediate `follow()` catches an env event that arrived between
  // the first render and this effect. Outside the Android client this is a
  // no-op, because no env arrives and `hostClock()` is null.
  useEffect(() => {
    const follow = () => {
      if (timeFormatChosen.current) return
      const device = hostClock()
      if (device) setTimeFormat(device)
    }
    follow()
    return onHostEnv(follow)
  }, [])

  /** Chosen from a picker rather than cycled, unlike the toggles around it: the
   *  list will grow past two, and a control you press repeatedly to find the
   *  language you read is the wrong shape for the one setting a reader may not
   *  be able to read the labels of. */
  const changeLanguage = useCallback((next: Language) => {
    setLanguage(next)
    saveSettings({ language: next })
  }, [])

  // Live updates: a server-side *data* change bumps `rev`, which the views
  // watch. One user action can publish several events in a burst (e.g. a move
  // is a delete + create) — debounce so they coalesce into a single refetch pass.
  //
  // A settings write is not a data change. It is published to every subscriber
  // including the tab that made it, and bumping `rev` for it cost 1 + N requests
  // per event in TasksView (and 1 + N more in HomeView) — so one drag of an
  // appearance slider, which writes on every step, became a request storm that
  // also replaced the tasks array under any optimistic paint in flight. UI
  // preferences have nothing to say about task data, so they are not a reason
  // to refetch it.
  // Declared here rather than beside the other callbacks below because the SSE
  // effect needs it: an expired session is invisible to EventSource, so the
  // reconnect loop probes over HTTP and reports back through this.
  const onExpire = useCallback(() => setAuth('out'), [])

  // The one debounce in front of `rev`, shared by the SSE handler and the wake
  // listeners below, so an event and a wake arriving together are one refetch.
  const resyncTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const resync = useCallback(() => {
    clearTimeout(resyncTimer.current)
    resyncTimer.current = setTimeout(() => setRev((r) => r + 1), 250)
  }, [])
  // The live stream, while there is one, so a wake can reopen it.
  const live = useRef<Subscription | null>(null)

  useEffect(() => {
    if (auth !== 'in') return
    let settingsTimer: ReturnType<typeof setTimeout> | undefined
    let settingsWaits = 0
    // Hoisted out of the `settings_updated` branch because 'reconnect' needs it
    // too — see below.
    const armSettingsRefetch = () => {
      settingsTimer = setTimeout(() => {
        const busy = Object.keys(pendingPatch.current).length > 0
          || writesInFlight.current > 0
        if (busy && settingsWaits < 20) { settingsWaits += 1; armSettingsRefetch(); return }
        settingsWaits = 0
        setSettingsRev((r) => r + 1)
      }, 250)
    }
    const unsubscribe = subscribe((type) => {
      // A RECONNECT is both kinds of change. `subscribe` emits it on the first
      // `onopen` after a drop because the server replays nothing: every event
      // published while the stream was down is gone, and the reconnect stands
      // in for all of them — which has to include a `settings_updated` from
      // another device. Treating it as a data change only left this tab holding
      // whatever the blob said before the lid closed, and the next list-shaped
      // gesture wrote that stale array back whole (the shallow-merge loss the
      // `settings_updated` branch below describes), except through a window the
      // live stream never saw. So: re-read the settings AND fall through to the
      // `rev` bump.
      if (type === 'reconnect') {
        clearTimeout(settingsTimer)
        armSettingsRefetch()
      }
      if (type === 'settings_updated') {
        // Re-read the SETTINGS — but never bump `rev`, which is what the bare
        // early return here was protecting: one appearance-slider drag would
        // otherwise fire a full lists+tasks refetch per step.
        //
        // Dropping the event entirely was the other half of the problem. This is
        // the only place `api.getSettings` is reached from, and its effect keys
        // on an auth transition, so a tab open since this morning held this
        // morning's blob for the rest of the day. `store.update_settings` merges
        // SHALLOWLY, and every list-shaped preference — task_groups,
        // hidden_lists, archived_calendars, dashboard, tab_order, appearance —
        // is written back WHOLE from local state. So creating a group on the
        // phone and then renaming a different one in the stale desktop tab sent
        // `{task_groups: [<this morning's array>]}` and the new group was gone
        // from the account, silently, on both devices. Same shape wipes a theme
        // saved on another device.
        //
        // Held off while this tab has a write of its own outstanding: re-reading
        // now would paint the value the write is about to replace.
        //
        // Two things that check gets wrong if it is a bare `pendingPatch` test
        // at the moment the event ARRIVES. `pendingPatch` is emptied when the
        // debounced PUT is ISSUED, not when it lands, so the whole flight of the
        // request looked idle — and the server publishes `settings_updated` to
        // every subscriber INCLUDING the tab that wrote it, so the event racing
        // that window is exactly the common case. And a gesture that starts
        // inside the 250ms debounce was never seen at all.
        //
        // So: check on the trailing edge, count in-flight requests too, and WAIT
        // rather than drop. Dropping is not safe here — the event may be another
        // device's, and this is the only path that re-reads settings, so a
        // dropped one leaves the tab holding a stale blob that the next
        // list-shaped write sends back whole. Capped at ~5s so a hung request
        // cannot silence the refetch for good; a refetch that does race a write
        // is a flicker, and the trailing write still wins.
        clearTimeout(settingsTimer)
        armSettingsRefetch()
        return
      }
      if (type === 'focus_updated') {
        // The session moved — a pause, a phase, a row set aside. The surface
        // re-reads the session and nothing else; see `focusRev`.
        setFocusRev((r) => r + 1)
        return
      }
      if (type === 'mail_updated') {
        // A scan finished or a suggestion was decided. Neither is task data,
        // and routing it through `rev` would refetch every list, task and
        // calendar window for a change that touched none of them.
        setMailRev((r) => r + 1)
        return
      }
      if (type === 'share_created' || type === 'share_updated' || type === 'share_deleted') {
        // A share is not task or calendar data, so a refetch of every list, task
        // and calendar window would be a cost with no reader. The Home Shares
        // module re-reads on `sharesRev`; Settings → Shares keeps itself
        // current, and merges `last_seen_at` on its own timer.
        setSharesRev((r) => r + 1)
        return
      }
      resync()
    }, onExpire)
    live.current = unsubscribe
    return () => {
      live.current = null
      clearTimeout(resyncTimer.current)
      clearTimeout(settingsTimer)
      unsubscribe()
    }
  }, [auth, onExpire, resync])

  // Reopen the live stream when the app comes back. After the machine sleeps
  // the EventSource can be half-open: the connection is dead but its readyState
  // is still OPEN, and a half-open EventSource never fires `onerror`, so it
  // never reports a drop, the events published while asleep are lost — settings
  // from another device among them — and the 'reconnect' resync above never
  // runs. Today then names tasks this tab never fetched. `kick()` closes it and
  // opens a new one as a drop, and that stream's 'reconnect' re-reads the
  // settings and bumps `rev`. A bare `resync()` is only the fallback for when no
  // stream is live.
  //
  // Not on every `visibilitychange`, which fires constantly in ordinary use:
  // only after the page was hidden for a while, when the network returns, when
  // the page is restored from the back-forward cache — and when the wake
  // detector below sees the machine slept. That last one is the path the
  // desktop clients rely on: their hosts (WebView2, WebKitGTK) report nothing
  // to the page around sleep, a window left in front through a lid close never
  // goes hidden, and `online` does not fire when the network did not change.
  useEffect(() => {
    if (auth !== 'in') return
    const wake = () => {
      const sub = live.current
      if (sub?.kick) sub.kick()
      else resync()
    }
    let hiddenAt: number | null = null
    let last = Date.now()
    const onVisibility = () => {
      last = Date.now()
      if (document.visibilityState === 'hidden') {
        hiddenAt = Date.now()
        return
      }
      if (document.visibilityState !== 'visible' || hiddenAt === null) return
      const away = Date.now() - hiddenAt
      hiddenAt = null
      if (away >= RESYNC_AFTER_HIDDEN_MS) wake()
    }
    // The wake detector, which needs nothing from the host. A hidden tab is
    // skipped rather than given a wider gap, because browsers throttle its
    // timers to about once a minute and that would read as sleep — and coming
    // back from hidden is the visibility path's job anyway. `last` is reset on
    // every visibility change, so the time spent hidden is never a gap either.
    const tick = setInterval(() => {
      const now = Date.now()
      const gap = now - last
      last = now
      if (document.visibilityState === 'visible' && gap > WAKE_GAP_MS) wake()
    }, WAKE_TICK_MS)
    const onPageShow = (e: PageTransitionEvent) => { if (e.persisted) wake() }
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('online', wake)
    window.addEventListener('pageshow', onPageShow)
    return () => {
      clearInterval(tick)
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('online', wake)
      window.removeEventListener('pageshow', onPageShow)
    }
  }, [auth, resync])

  // Dismiss the settings menu on an outside click (like Søren's). Escape is
  // SettingsMenu's own: it has a drill-down to unwind — the archived-calendar
  // agenda, then the section, then the menu — and closing outright from here
  // would skip those steps.
  useEffect(() => {
    if (!settingsOpen) return
    const onClick = (e: MouseEvent) => {
      const t = e.target as Node
      if (settingsRef.current?.contains(t) || gearRef.current?.contains(t)) return
      // A press on "Discard changes?" is outside the menu but answers it: its
      // own buttons decide whether Settings closes, and "Keep editing" must
      // not lose the text it is keeping.
      if (isAskingToDiscard()) return
      setSettingsOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [settingsOpen])

  const changeTheme = useCallback((next: 'light' | 'dark') => {
    applyTheme(next)
    // Persist to the account so the choice follows the user to other browsers.
    saveSettings({ theme: next })
  }, [applyTheme])

  const toggleTheme = useCallback(() => {
    changeTheme(theme === 'dark' ? 'light' : 'dark')
  }, [theme, changeTheme])

  // Logging out clears the mirror; an expired session deliberately does not,
  // since it is usually the same person about to sign back in and keeping it
  // makes that instant.
  // Tear the UI down only if the sign-out actually landed. POST /api/logout is
  // the only thing that revokes the session token and the only thing that can
  // clear the HttpOnly cookie — JS cannot. Putting setAuth('out') in a `finally`
  // showed the login card either way, so a failed request left a live session
  // and a valid cookie behind while the user believed they were signed out, and
  // the rejection escaped an async onClick as an unhandled promise rejection.
  // A 401 is the one failure that means it worked: the session is already gone.
  const onLogout = async () => {
    try {
      await api.logout()
    } catch (e) {
      if (!(e instanceof AuthError)) {
        showToast(tr('app.logoutFailed'))
        return
      }
    }
    clearCache()
    setCacheUser('')
    setAuth('out')
  }

  // While /api/me is in flight the shell paints anyway — the tab strip is real
  // (seeded from the boot cache) and a click on it sticks, on the app's own
  // rule that a deliberate choice beats a stored one. This used to be
  // `return null`: a blank page for the first of four sequential round trips.
  const booting = auth === 'loading'

  // What the views are told about the frame (see shell.tsx). The collapse flag
  // is the one the per-view sidebars read under Classic: one "sidebar is
  // folded" preference, whichever sidebar the layout draws.
  const shell = useMemo(
    () => ({ layout, navSlot, navCollapsed: sideCollapsed, todayWide }),
    [layout, navSlot, sideCollapsed, todayWide])

  const settingsMenu = settingsOpen && (
    <SettingsMenu key={settingsKey} panelRef={settingsRef} initialSection={settingsAt}
      layout={layout} onToggleLayout={toggleLayout}
      todayWide={todayWide} onToggleTodayWide={toggleTodayWide}
      theme={theme} onToggleTheme={toggleTheme}
      onCustomizeAppearance={() => { setSettingsOpen(false); setAppearanceOpen(true) }}
      tabOrder={tabOrder} startTab={startTab}
      onTabOrderChange={changeTabOrder} onStartTabChange={changeStartTab}
      timeFormat={timeFormat} onToggleTimeFormat={toggleTimeFormat}
      language={language} onLanguageChange={changeLanguage}
      dayCapacity={dayCapacity} onDayCapacityChange={changeDayCapacity}
      dayCapacityByWeekday={dayCapacityByWeekday}
      onDayCapacityByWeekdayChange={changeDayCapacityByWeekday}
      homeTz={homeTz} onToggleHomeTz={toggleHomeTz}
      calFit={calFit} onToggleCalFit={toggleCalFit}
      archivedCals={archivedCals} onArchivedCalsChange={changeArchivedCals}
      showCompleted={showCompleted} onToggleShowCompleted={toggleShowCompleted}
      autoCloseParents={autoCloseParents}
      onToggleAutoCloseParents={toggleAutoCloseParents}
      staleOverdue={staleOverdue} onStaleOverdueChange={changeStaleOverdue}
      planOnDueToday={planOnDueToday}
      onTogglePlanOnDueToday={togglePlanOnDueToday}
      focus={focus} onFocusChange={changeFocus}
      notifyEnabled={notifyEnabled} onNotifyEnabledChange={changeNotifyEnabled}
      notifyTokenSet={notifyTokenSet} notifyTokenEnv={notifyTokenEnv}
      onNotifyTokenChange={changeNotifyToken}
      notifyTriggers={notifyTriggers} onNotifyTriggersChange={changeNotifyTriggers}
      notifyDigestTime={notifyDigestTime}
      onNotifyDigestTimeChange={changeNotifyDigestTime}
      notifyEventLead={notifyEventLead}
      onNotifyEventLeadChange={changeNotifyEventLead}
      notifyEveningTime={notifyEveningTime}
      onNotifyEveningTimeChange={changeNotifyEveningTime}
      notifyTaskLead={notifyTaskLead}
      onNotifyTaskLeadChange={changeNotifyTaskLead}
      mailRev={mailRev}
      user={user} sessionTtl={sessionTtl} onCycleSessionTtl={cycleSessionTtl}
      onLogout={onLogout} onExpire={onExpire}
      onEnterDisplayMode={enterDisplayMode}
      onClose={() => setSettingsOpen(false)} />
  )

  // The views, identical under both frames. Only what surrounds them changes:
  // Classic draws them as the shell's own children under the top bar, exactly
  // as it always has; the sidebar layout draws them in `.frame-main` beside
  // the app sidebar (or above the tab bar on a phone).
  const views = (<>
    {booting && <div className="work"><div className="content" aria-busy="true" /></div>}
    {!booting && tab === 'tasks' && (
      <TasksView onExpire={onExpire} view={tasksView} onView={changeTasksView}
        sideCollapsed={sideCollapsed} onToggleSide={toggleSide}
        hiddenLists={hiddenLists} onHiddenListsChange={changeHiddenLists}
        groups={taskGroups} onGroupsChange={changeTaskGroups}
        collapsedGroups={collapsedGroups} onCollapsedGroupsChange={changeCollapsedGroups}
        collapsedTasks={collapsedTasks} onCollapsedTasksChange={changeCollapsedTasks}
        showCompleted={showCompleted} mailRev={mailRev}
        ask={tasksAsk} onAskHandled={() => setTasksAsk(null)} />
    )}
    {!booting && tab === 'calendar' && calView === 'month' && (
      <CalendarView onExpire={onExpire} cursor={cursor} onCursorChange={setCursor}
        sideCollapsed={sideCollapsed} onToggleSide={toggleSide}
        hiddenCalendars={hiddenCals} onHiddenCalendarsChange={changeHiddenCals}
        archivedCalendars={archivedCals} onArchivedCalendarsChange={changeArchivedCals}
        calTaskLists={calTaskLists} onCalTaskListsChange={changeCalTaskLists}
        calShowDone={calShowDone} onCalShowDoneChange={toggleCalShowDone}
        fit={calFit}
        viewTabs={<CalendarViewTabs view={calView} onView={pickCalView}
          takeFocus={takeCalViewFocus} />} />
    )}
    {!booting && tab === 'calendar' && calView === 'scheduling' && (
      <SchedulingView rev={rev} onExpire={onExpire}
        viewTabs={<CalendarViewTabs view={calView} onView={pickCalView}
          takeFocus={takeCalViewFocus} />} />
    )}
    {!booting && tab === 'today' && (
      // The same two calendar-visibility sets the Home dashboard is handed,
      // and read-only here for the same reason: the Calendar tab owns editing
      // (and pruning) them. Passing them is not cosmetic — TodayView asks the
      // data layer for the same window over the same calendar SET, and
      // `requestWindow` keys its dedupe on that set, so a Today tab that
      // asked over the archived calendars too would re-fan-out over every
      // calendar on each switch between the two tabs.
      <TodayView rev={rev} onExpire={onExpire}
        hiddenCalendars={hiddenCals} archivedCalendars={archivedCals}
        staleOverdueDays={staleOverdue} planOnDueToday={planOnDueToday}
        onStartWorking={enterFocus} />
    )}
    {!booting && tab === 'home' && (
      <HomeView rev={rev} onExpire={onExpire} staleOverdueDays={staleOverdue}
        layout={dashboard} onLayoutChange={changeDashboard}
        hiddenCalendars={hiddenCals} archivedCalendars={archivedCals}
        mailRev={mailRev} sharesRev={sharesRev}
        onOpenSuggested={openSuggested} onOpenSettings={openSettingsAt} />
    )}
  </>)

  // The shell stays, and says why it is short. `auth === 'offline'` means
  // `/api/me` could not be reached, NOT that the session ended — so the
  // cached rows the views seed from are still on screen underneath this,
  // which is the whole point of the disk mirror. Retry re-runs boot; so
  // does coming back online or returning to the tab.
  const offlineBar = auth === 'offline' && (
    <div className="offline-bar" role="status">
      <span>{tr('app.offline')}</span>
      <button className="btn ghost" onClick={retryBoot}>{tr('app.retry')}</button>
    </div>
  )

  // The provider sits above the auth branch, not inside the signed-in one:
  // inside, resolving the session would swap the root element type and remount
  // everything under it. `enabled` is what keeps it from talking to a server
  // that has not yet said who we are.
  return (
    <DataProvider rev={rev} onExpire={onExpire} taskGroups={taskGroups} enabled={auth === 'in'}>
      {/* Per session, and only once its folds are the account's: see
          `foldsLoaded`. The key starts each session's follower fresh. */}
      {auth === 'in' && foldsLoaded && (
        <FoldFollower key={user} collapsed={collapsedTasks} onChange={changeCollapsedTasks} />
      )}
      {/* Signed out there is no account to ask, so the browser's preference is
          the best answer available — see `deviceLanguage`. It is used ONLY in
          that state: once a session resolves the account's setting wins, back to
          English included. */}
      <I18nProvider value={auth === 'out' ? deviceLanguage() : language}>
      <TimeFormatProvider value={timeFormat}>
      {auth === 'out'
        ? <Login onLogin={(u) => { setCacheUser(u); setUser(u); setAuth('in') }} />
        : (
    // One shell for both booting and signed in, rather than two trees swapped
    // over: React reconciles by element type, so a different root would throw
    // the boot markup away and mount a fresh tree — losing the very frame this
    // exists to paint (and any click already in flight against it).
    <ShellProvider value={shell}>
    <AddActionProvider register={adds.register}>
    {/* iOS Home Screen web apps only (styles/app.css, ios-web-app.ts): beside the
        shell, so it is on screen exactly when the shell is. */}
    <div className="status-strip" aria-hidden="true" />
    <div className="shell" data-layout={layout}
      data-display={displayMode ? '' : undefined}>
      {focusOpen ? (
        // A cold load of /focus — the floating window's whole life — must not
        // flash the tab strip for the one /api/me round trip: at 408px wide
        // that is the phone strip, in a window that will never show it. The
        // shell's root element is unchanged, so the reconciliation argument
        // above still holds.
        booting
          ? <div className="focus" aria-busy="true" />
          : <FocusView rev={rev} focusRev={focusRev} onExpire={onExpire} onLeave={leaveFocus}
              settings={focus} floating={floating} />
      ) : displayMode ? (
        // Display mode: the desk unit's face and nothing of the app around
        // it. Checked before the layout, because a display draws neither.
        // Not while booting: the face needs a session to ask for its frame.
        booting
          ? <div className="dmode" aria-busy="true" />
          : <DisplayModeFrame mode={displayMode} onMode={changeDisplayMode}
              onExit={leaveDisplayMode} onExpire={onExpire} rev={rev} />
      ) : layout === 'sidebar' ? (
        // The settings menu is the frame's last child, not the nav's: inside
        // the nav it would inherit the nav's custom properties and control
        // sizes, and be announced as part of the Views landmark. And it holds
        // the same position whichever nav is drawn, so crossing the phone
        // breakpoint keeps the one instance — section, panel and all — the
        // way Classic's single copy in `.topbar` does.
        <div className="frame" data-nav={sideCollapsed ? 'folded' : undefined}>
          {!isMobile && (
            <AppNav tabOrder={tabOrder} tab={tab} onTab={changeTab} booting={booting}
              gearRef={gearRef} settingsOpen={settingsOpen}
              onToggleSettings={toggleSettings}
              collapsed={sideCollapsed} onToggleCollapsed={toggleSide}
              slotRef={setNavSlot} />
          )}
          <div className="frame-main">
            {views}
            {offlineBar}
          </div>
          {isMobile && (
            <TabBar tabOrder={tabOrder} tab={tab} onTab={changeTab} booting={booting}
              gearRef={gearRef} settingsOpen={settingsOpen}
              onToggleSettings={toggleSettings} onAdd={adds.opens[tab]} />
          )}
          {settingsMenu}
        </div>
      ) : (<>
      <div className="topbar">
        <span className="brand">Smylte<span className="dot">.</span></span>
        {/* The strip SCROLLS on a phone (see app.css), which means the tab you
            are actually on can start out beyond the right edge — four tabs can
            come to more than a narrow bar holds. Nothing else brings it back, so the
            active one is scrolled into view whenever it changes and on the
            first paint, which is the reload case: land on Calendar, reload,
            and without this the bar opens showing Today with no indication of
            where you are.

            `inline: 'nearest'` so a tab already visible does not jog the strip,
            and `block: 'nearest'` so this never scrolls the PAGE vertically —
            the default is 'start', which would drag the whole view. */}
        <div className="tabs" ref={tabsRef}>
          {/* `aria-current="page"`, not `role="tab"`: the strip IS the app's
              page-level navigation — each tab is a whole view, and Focus is a
              real address beside them — and the class alone told assistive
              tech nothing, so a screen reader heard four identical buttons
              with no way to tell which view was open. (SettingsMenu's nav is
              the tablist; keeping the strip as buttons is also what keeps
              its *Tasks* apart from that nav's *Tasks* by role.) */}
          {tabOrder.map((t) => (
            <button key={t} className={`tab ${tab === t ? 'active' : ''}`}
              ref={t === tab ? activeTabRef : undefined}
              aria-current={tab === t ? 'page' : undefined}
              onClick={() => changeTab(t)}>
              {tr(TAB_LABELS[t])}
            </button>
          ))}
        </div>
        <span className="spacer" />
        {booting ? null : (
        <button ref={gearRef} className={`icon-btn ${settingsOpen ? 'active' : ''}`}
          title={tr('app.settings')} aria-label={tr('app.settings')}
          onClick={toggleSettings}>
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor"
            strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
        </button>
        )}

        {settingsMenu}
      </div>
      {/* A box of its own so the views are one stacking context; see `.views`
          in app.css for why that keeps their scroll bars off Settings. */}
      <div className="views">{views}</div>
      </>)}
      {appearanceOpen && (
        <AppearancePanel appearance={appearance} onChange={changeAppearance}
          mode={theme === 'dark' ? 'dark' : 'light'} onMode={changeTheme}
          wallpaperAccent={wallpaperRamp ? { on: wallpaperAccent, onToggle: changeWallpaperAccent } : undefined}
          onClose={() => setAppearanceOpen(false)} />
      )}
      {(layout === 'classic' || focusOpen || displayMode) && offlineBar}
      {/* The one "Discard changes?" dialog, for whichever layer Back asked
          about. Only the Android client's Back opens it. */}
      <DiscardPrompt />
      {toast && (
        <div className="toast" role="alert">
          <span>{toast}</span>
          <button className="icon-btn" aria-label={tr('app.dismiss')}
            onClick={() => setToast(null)}>✕<IconInk icon="close" /></button>
        </div>
      )}
    </div>
    </AddActionProvider>
    </ShellProvider>
        )}
      </TimeFormatProvider>
      </I18nProvider>
    </DataProvider>
  )
}


