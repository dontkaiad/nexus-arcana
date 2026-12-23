// Offline queue hook.
import React, { useEffect, useState } from "react";
import { flushOfflineQueue, outboxCount } from "../api";

// #189: офлайн-очередь на запись. Держит счётчик, флашит при появлении сети /
// при монтировании / раз в 30с. Возвращает { queued, online, flushNow }.
export function useOfflineQueue() {
  const [queued, setQueued] = useState(() => outboxCount());
  const [online, setOnline] = useState(() =>
    typeof navigator === "undefined" ? true : navigator.onLine !== false);

  const flushNow = React.useCallback(async () => {
    const r = await flushOfflineQueue();
    setQueued(outboxCount());
    return r;
  }, []);

  useEffect(() => {
    const sync = () => setQueued(outboxCount());
    const onOnline = () => { setOnline(true); flushNow(); };
    const onOffline = () => setOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    // счётчик мог измениться из apiPost в другом компоненте — опрашиваем
    const poll = setInterval(() => {
      sync();
      if (outboxCount() > 0 && (navigator.onLine !== false)) flushNow();
    }, 30000);
    flushNow();          // при монтировании
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      clearInterval(poll);
    };
  }, [flushNow]);

  return { queued, online, flushNow, refresh: () => setQueued(outboxCount()) };
}
