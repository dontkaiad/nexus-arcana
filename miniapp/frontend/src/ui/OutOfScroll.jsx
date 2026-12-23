// The screen's scroller is masked at the bottom, and a mask clips `position: fixed` descendants.
// An overlay rendered inside a screen leaves through here; anywhere else it stays in place,
// so a sheet inside a full-screen window keeps that window's stacking order.
import { useCallback, useState } from "react";
import { createPortal } from "react-dom";

export function OutOfScroll({ children }) {
  const [host, setHost] = useState(undefined);
  const probe = useCallback((el) => {
    if (el) setHost(el.closest(".app-scroll") ? el.closest(".app-shell-root") : null);
  }, []);
  if (host === undefined) return <span ref={probe} hidden />;
  return host ? createPortal(children, host) : children;
}
