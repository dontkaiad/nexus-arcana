// Weather icon and city name helpers.
import { CloudFog, CloudRain, CloudSnow, CloudSun, Sun } from "lucide-react";

// ═══════════════════════════════════════════════════════════════
// NEXUS — MY DAY
// ═══════════════════════════════════════════════════════════════

// Эмодзи для погоды рисовались пустым квадратиком в Telegram WebView —
// воспроизводилось и на Android, и на macOS, т.е. дело не в конкретных
// кодпоинтах/variation selector'ах, а в том, что embedded webview не всегда
// умеет в цветной emoji-шрифт. SVG-иконки не зависят от шрифтов вообще.
export const WEATHER_ICON = {
  clear: Sun,
  cloudy: CloudSun,
  rain: CloudRain,
  snow: CloudSnow,
  fog: CloudFog,
};

// wave8.24: длинные англ. имена города ломают шапку «Мой день»; рисуем
// короткие RU-формы, неизвестные просто обрезаем по первому слову.
const CITY_SHORT = {
  "Saint Petersburg": "СПб",
  "Moscow": "Москва",
  "New York": "NYC",
  "Los Angeles": "LA",
  "Istanbul": "Стамбул",
  "Tbilisi": "Тбилиси",
  "Yerevan": "Ереван",
  "Bangkok": "Бангкок",
  "Dubai": "Дубай",
  "Berlin": "Берлин",
  "Paris": "Париж",
  "Amsterdam": "Амстердам",
  "Rome": "Рим",
  "Madrid": "Мадрид",
  "London": "Лондон",
  "Tokyo": "Токио",
  "Shanghai": "Шанхай",
};

export const shortCity = (c) => CITY_SHORT[c] || (c ? c.split(/[ ,]/)[0] : "");
