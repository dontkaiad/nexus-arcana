// Taken from the design reference (_design_refs/living-sky.html) as they are.
export const ICONS = {
  "user": "M16 15a6 6 0 1 0 0-12 6 6 0 0 0 0 12ZM5 29c0-7 5-11 11-11s11 4 11 11",
  "pin": "M16 29V19M9 4h14l-2 3v7l4 5H7l4-5V7z",
  "eye": "M2 16s5-9 14-9 14 9 14 9-5 9-14 9S2 16 2 16ZM16 20a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z",
  "brain": "M12 5a5 5 0 0 0-5 4 5 5 0 0 0 0 9 5 5 0 0 0 5 9m0-22v22m0-22a5 5 0 0 1 5 4 5 5 0 0 1 0 9 5 5 0 0 1-5 9M8 13h4m0 6h5",
  "ppl": "M12 15a5 5 0 1 0 0-10 5 5 0 0 0 0 10ZM3 28c0-6 4-9 9-9s9 3 9 9M22 6a5 5 0 0 1 0 9m2 4c4 1 6 4 6 9",
  "box": "M4 10 16 4l12 6v12l-12 6-12-6V10Zm0 0 12 6 12-6M16 16v12",
  "cart": "M3 5h4l3 15h15l3-11H8M12 27h.1M23 27h.1",
  "chk": "M5 16l7 7L27 8",
  "cal": "M5 8h22v19H5zM5 14h22M11 4v7M21 4v7",
  "coin": "M16 28a12 12 0 1 0 0-24 12 12 0 0 0 0 24ZM12 22V10h5a4 4 0 0 1 0 8h-7",
  "note": "M7 4h13l6 6v18H7zM19 4v7h7M12 17h9M12 22h6",
  "cat": "M6 28V6l6 5h8l6-5v22ZM12 18h.1M20 18h.1M14 23h4",
  "hang": "M16 11V9a3 3 0 1 1 3-3M16 11 3 22c-1 1 0 3 2 3h22c2 0 3-2 2-3L16 11Z",
  "star": "M16 3l3 10 10 3-10 3-3 10-3-10-10-3 10-3z",
  "bag": "M4 11h24v16H4zM12 11V6h8v5M4 18h24",
  "plus": "M16 6v20M6 16h20",
  "bell": "M8 22V14a8 8 0 0 1 16 0v8l2 3H6zM13 28a3 3 0 0 0 6 0",
  "cake": "M6 28V17h20v11ZM6 22c4 3 6-2 10 0s6 1 10 0M16 17v-6M16 5v2",
  "moon": "M22 4a12 12 0 1 0 6 20A11 11 0 0 1 22 4Z",
  "eyeoff": "M2 16s5-9 14-9 14 9 14 9-5 9-14 9S2 16 2 16ZM5 27 27 5",
  "mic": "M16 3a4 4 0 0 0-4 4v8a4 4 0 0 0 8 0V7a4 4 0 0 0-4-4ZM7 15a9 9 0 0 0 18 0M16 24v5",
  "photo": "M4 9h6l2-4h8l2 4h6v18H4zM16 23a5 5 0 1 0 0-10 5 5 0 0 0 0 10Z",
  "cards": "M9 7l12-3 5 20-12 3zM9 7 5 9l3 17 6 1",
  "fire": "M16 3c1 7 8 9 8 16a8 8 0 0 1-16 0c0-4 3-5 4-9 2 2 3 4 3 6 2-3 2-8 1-13Z",
  "book": "M16 8c-3-3-7-3-12-3v20c5 0 9 0 12 3 3-3 7-3 12-3V5c-5 0-9 0-12 3Zm0 0v20"
}

// the sun with an eye (Nexus) and the crescent with a star (Arcana); `.spin` turns slowly
export const EMBLEM_DAY = "<svg viewBox=\"0 0 64 64\" aria-hidden=\"true\"><defs><linearGradient id=\"eg\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"1\"><stop stop-color=\"#fff6d6\"/><stop offset=\".5\" stop-color=\"#ffd77a\"/><stop offset=\"1\" stop-color=\"#e59a3c\"/></linearGradient></defs><g class=\"spin\" fill=\"url(#eg)\" stroke=\"url(#eg)\" stroke-linejoin=\"round\" stroke-linecap=\"round\"><path stroke-width=\".8\" d=\"M28.5 14.8L32.0 2.0L35.5 14.8ZM41.7 17.4L53.2 10.8L46.6 22.3ZM49.2 28.5L62.0 32.0L49.2 35.5ZM46.6 41.7L53.2 53.2L41.7 46.6ZM35.5 49.2L32.0 62.0L28.5 49.2ZM22.3 46.6L10.8 53.2L17.4 41.7ZM14.8 35.5L2.0 32.0L14.8 28.5ZM17.4 22.3L10.8 10.8L22.3 17.4Z\"/><path stroke-width=\"1.8\" d=\"M49.1 39.1L55.1 41.6M39.1 49.1L41.6 55.1M24.9 49.1L22.4 55.1M14.9 39.1L8.9 41.6M14.9 24.9L8.9 22.4M24.9 14.9L22.4 8.9M39.1 14.9L41.6 8.9M49.1 24.9L55.1 22.4\"/></g><circle cx=\"32\" cy=\"32\" r=\"14.5\" fill=\"url(#eg)\"/><circle cx=\"32\" cy=\"32\" r=\"11.2\" fill=\"none\" stroke=\"#8a4f12\" stroke-opacity=\".55\" stroke-width=\"1\"/><path d=\"M23.500 32q8.500-8 17 0-8.500 8-17 0Z\" fill=\"none\" stroke=\"#7a430c\" stroke-width=\"1.5\" stroke-linejoin=\"round\"/><circle cx=\"32\" cy=\"32\" r=\"2.600\" fill=\"#7a430c\"/></svg>"

export const EMBLEM_NIGHT = "<svg viewBox=\"0 0 64 64\" aria-hidden=\"true\"><defs><linearGradient id=\"emg\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"1\"><stop stop-color=\"#fff\"/><stop offset=\".55\" stop-color=\"#d5dcff\"/><stop offset=\"1\" stop-color=\"#8f9be0\"/></linearGradient></defs><g class=\"spin\" fill=\"url(#emg)\"><circle cx=\"32.0\" cy=\"3.5\" r=\"1.7\"/><circle cx=\"46.2\" cy=\"7.3\" r=\"0.9\"/><circle cx=\"56.7\" cy=\"17.8\" r=\"0.9\"/><circle cx=\"60.5\" cy=\"32.0\" r=\"1.7\"/><circle cx=\"56.7\" cy=\"46.2\" r=\"0.9\"/><circle cx=\"46.2\" cy=\"56.7\" r=\"0.9\"/><circle cx=\"32.0\" cy=\"60.5\" r=\"1.7\"/><circle cx=\"17.8\" cy=\"56.7\" r=\"0.9\"/><circle cx=\"7.3\" cy=\"46.3\" r=\"0.9\"/><circle cx=\"3.5\" cy=\"32.0\" r=\"1.7\"/><circle cx=\"7.3\" cy=\"17.7\" r=\"0.9\"/><circle cx=\"17.7\" cy=\"7.3\" r=\"0.9\"/></g><path fill=\"url(#emg)\" d=\"M36.500 11.500A21 21 0 1 0 51.500 40.500 17.200 17.200 0 1 1 36.500 11.500Z\"/><path d=\"M24 17.500A17.500 17.500 0 0 0 40 47.800\" fill=\"none\" stroke=\"#4a4f9a\" stroke-opacity=\".55\" stroke-width=\"1.100\" stroke-linecap=\"round\"/><path fill=\"url(#emg)\" d=\"M42 23.500l1.900 5.600 5.600 1.900-5.600 1.900L42 38.500l-1.900-5.600-5.600-1.900 5.600-1.900Z\"/></svg>"
