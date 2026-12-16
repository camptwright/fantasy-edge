"use client";
import Link from "next/link";
import { useRouter, usePathname, useSearchParams } from "next/navigation";
import { useEffect, useRef, type ComponentProps } from "react";
import { beginNavigation, completeNavigation, navigationPending } from "@/lib/navigation-guard";

// No viewport fan-out: only the destination the owner pauses on is prefetched.
const prefetched = new Map<string, number>();
export function allowIntentPrefetch(href: string, now = Date.now()): boolean {
  if (!href.startsWith("/") || href.startsWith("//") || now - (prefetched.get(href) ?? -Infinity) < 15000) return false;
  if (prefetched.size >= 40) prefetched.delete(prefetched.keys().next().value!);
  prefetched.set(href, now);
  return true;
}

export function IntentLink({href, onMouseEnter, onMouseLeave, onFocus, onBlur, onClick, ...props}:
  Omit<ComponentProps<typeof Link>, "href" | "prefetch"> & {href: string}) {
  const router = useRouter();
  const pathname = usePathname(), search = useSearchParams();
  useEffect(() => {completeNavigation(window.location.href);}, [pathname, search]);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancel = () => {if (timer.current) clearTimeout(timer.current); timer.current = null;};
  const intend = () => {cancel(); timer.current = setTimeout(() => {
    if (!navigationPending() && allowIntentPrefetch(href)) router.prefetch(href);
    timer.current = null;
  }, 160);};
  useEffect(() => () => {if (timer.current) clearTimeout(timer.current);}, [href]);
  return <Link {...props} href={href} prefetch={false}
    onClick={event => {
      cancel();
      onClick?.(event);
      if (!event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
          && !props.download && (!props.target || props.target === '_self')) beginNavigation(href);
    }}
    onMouseEnter={event => {onMouseEnter?.(event); intend();}}
    onMouseLeave={event => {onMouseLeave?.(event); cancel();}}
    onFocus={event => {onFocus?.(event); intend();}}
    onBlur={event => {onBlur?.(event); cancel();}} />;
}
