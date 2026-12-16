/** A stalled client transition must retain ordinary link navigation semantics. */
export const NAVIGATION_DEADLINE_MS = 5000;
let pending: { href: string; timer: ReturnType<typeof setTimeout> } | null = null;

export function navigationPending(): boolean { return pending !== null; }

export function finishNavigation() {
  if (pending) clearTimeout(pending.timer);
  pending = null;
}

export function completeNavigation(href: string) {
  if (pending?.href === href) finishNavigation();
}

export function beginNavigation(href: string) {
  if (typeof window === 'undefined') return;
  const destination = new URL(href, window.location.href);
  finishNavigation();
  if (destination.origin !== window.location.origin) return;
  if (destination.href === window.location.href) return;
  pending = {href: destination.href, timer: setTimeout(() => {
    const target = pending?.href;
    pending = null;
    if (target && window.location.href !== target) window.location.assign(target);
  }, NAVIGATION_DEADLINE_MS)};
}
