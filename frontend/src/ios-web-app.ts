// iOS 27 draws a frosted blur across the top of a Home Screen web app, about 40pt
// below the status bar, even at scroll top, and nothing turns it off: theme-color
// and apple-mobile-web-app-status-bar-style do not reach it. WebKit drops the blur
// and fills the status bar with a solid colour when it finds an opaque, full-width
// fixed element at the top edge, so the page puts one there (styles/app.css,
// `.status-strip`). See https://bugs.webkit.org/show_bug.cgi?id=329103 and
// https://bugs.webkit.org/show_bug.cgi?id=325807.

/** True in an iOS Home Screen web app, and nowhere else.
 *
 *  Two facts are needed. Standalone: Safari's own `navigator.standalone`, or the
 *  `display-mode` media query. iOS WebKit: `-webkit-touch-callout` is a property
 *  only iOS WebKit knows, which keeps an installed PWA on Android or the desktop
 *  (also standalone) from getting a strip it has no use for. Neither `matchMedia`
 *  nor `CSS` is assumed to exist. */
export function isIosWebApp(win: Window): boolean {
  const standalone =
    (win.navigator as Navigator & { standalone?: boolean }).standalone === true ||
    win.matchMedia?.('(display-mode: standalone)').matches === true
  if (!standalone) return false
  const css = (win as Window & { CSS?: typeof CSS }).CSS
  return typeof css?.supports === 'function' && css.supports('-webkit-touch-callout', 'none')
}

/** Mark the document as an iOS Home Screen web app, for the stylesheet. Never
 *  removes the mark: it is set once, before the first render. */
export function markIosWebApp(win: Window = window): void {
  if (isIosWebApp(win)) win.document.documentElement.dataset.iosWebApp = ''
}
