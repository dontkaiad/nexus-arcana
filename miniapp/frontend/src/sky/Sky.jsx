// The DOM of the living sky; everything that moves is driven by engine.js.
import { useEffect, useRef } from "react";
import { createSky } from "./engine.js";
import { dawnPlan } from "./dawn.js";
import { ownerOffset } from "./ownerClock.js";
import { ownerNow } from "./timeOfDay.js";
import "./sky.css";

const DAWN_KEY = "sky_dawn";

function rise(engine, night) {
  let lastDate = null;
  const today = ownerNow(ownerOffset()).date;
  try {
    lastDate = localStorage.getItem(DAWN_KEY);
    localStorage.setItem(DAWN_KEY, today);
  } catch { /* приватный режим */ }
  const plan = dawnPlan({ lastDate, today, night, calm: window.matchMedia("(prefers-reduced-motion: reduce)").matches });
  if (plan) engine.rise(plan);
}

export function Sky({ night, scene, engineRef, contentRef, headerRef, onNight, carrier }) {
  const sky = useRef(null);
  const fx = useRef(null);
  const sea = useRef(null);
  const disc = useRef(null);
  const orb = useRef(null);
  const notify = useRef(onNight);
  notify.current = onNight;

  useEffect(() => {
    const engine = createSky(
      { sky: sky.current, fx: fx.current, sea: sea.current, disc: disc.current, orb: orb.current },
      { night, scene, content: contentRef, header: headerRef, onNight: (n) => notify.current(n), carrier },
    );
    engineRef.current = engine;
    rise(engine, night);
    return () => { engine.destroy(); engineRef.current = null; };
    // the engine is created once; later changes go through setScene / goTo / jump
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { engineRef.current?.setScene(scene); }, [scene, engineRef]);

  return (
    <>
      <canvas ref={sky} className="sky-canvas" aria-hidden="true" />
      <canvas ref={fx} className="sky-fx" aria-hidden="true" />
      <canvas ref={sea} className="sky-sea" aria-hidden="true" />
      <canvas ref={disc} className="sky-disc" width="384" height="384" aria-hidden="true" />
      <button ref={orb} type="button" className="sky-orb"
        aria-label={night ? "Луна: перейти в Nexus, к дню" : "Солнце: перейти в Arcana, к ночи"} />
    </>
  );
}
