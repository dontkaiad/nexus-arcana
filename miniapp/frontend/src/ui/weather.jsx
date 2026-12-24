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

// The server names the city as it asks the forecast for it, mostly in English: the header writes it in Russian.
const CITY_RU = {
  "Saint Petersburg": "Санкт-Петербург",
  "Moscow": "Москва",
  "New York": "Нью-Йорк",
  "Los Angeles": "Лос-Анджелес",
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

export const cityName = (c) => CITY_RU[c] || (c && c !== "—" ? c : "");
