# OTA-обновления (expo-updates + EAS Update)

Правка только в JS/TS, переводах, картинках или веб-чате (`mobile/assets/webchat/index.html`)
доходит до установленных приложений без новой сборки и стора: публикуем обновление в EAS,
приложение скачивает его само.

Проект на expo.dev: `@sardorvs/forbusiness` (id в `mobile/app.json` → `extra.eas.projectId`).

## Каналы

| Канал | Кто получает | Откуда публикуется |
|---|---|---|
| `preview` | тестеры, внутреннее тестирование | push в `main` (CI) или `npm run update:preview` |
| `production` | пользователи из сторов | push в `prod` (CI) или `npm run update:production` |

Сборка «слушает» один канал:

- EAS Build — канал из профиля в `mobile/eas.json` (`preview`, `production`, `development`);
- локальная релизная сборка (`npx expo run:android --variant release`) — `APP_UPDATES_CHANNEL`
  из `.env` / `.env.production` (по умолчанию `preview`), его читает `mobile/app.config.js`.

## Как приложение обновляется

1. При каждом холодном старте expo-updates сам проверяет канал и в фоне качает обновление
   (`checkAutomatically: ON_LOAD`, `fallbackToCacheTimeout: 0` — запуск не ждёт сеть).
2. При возврате в приложение проверяем ещё раз, не чаще `EXPO_PUBLIC_UPDATE_CHECK_INTERVAL_MS`
   (15 мин) — `src/features/updates/useOtaUpdates.ts`.
3. Когда обновление скачано, появляется диалог «Обновление готово — Перезапустить / Позже»
   (`UpdatePrompt`). «Позже» — обновление применится при следующем запуске.
4. В Профиле под версией видно канал и короткий id обновления (`1.0.0 · preview · 1a2b3c4`).

В dev (`npx expo start`) всё это выключено: бандл идёт из Metro.

## runtimeVersion: когда нужна новая сборка

`runtimeVersion` = `version` из `app.json` (политика `appVersion`). Обновление попадает только
в сборки с той же версией. **OTA не может менять нативный код**, поэтому:

- новая нативная библиотека (`npx expo install …` с нативной частью), новый плагин или его
  настройки в `app.json`/`app.config.js`, разрешения, иконка, splash, обновление Expo SDK →
  **поднять `version`** в `app.json` и сделать новую сборку. Старые сборки на старой версии
  перестанут получать новые обновления — это и защищает их от JS, который ждёт нативный модуль,
  которого у них нет;
- всё остальное (экраны, логика, тексты, стили, веб-чат) — просто `eas update`.

Сомневаешься — поднимай версию: лишняя сборка дешевле упавшего у пользователей приложения.

## Публикация вручную

```bash
cd mobile
npm run update:preview        # спросит сообщение к обновлению
npm run update:production
```

Нужен вход: `npx eas login`. Значения `EXPO_PUBLIC_*` берутся из `.env.production` поверх `.env`
(как в релизной сборке), поэтому локально публикуется с твоими Google client id.

## CI (`.github/workflows/eas-update.yml`)

Push в `main` → `preview`, push в `prod` → `production` (только если менялось `mobile/**`),
плюс ручной запуск. В GitHub Environments `staging` и `production` нужно:

- секрет `EXPO_TOKEN` — expo.dev → Account settings → Access tokens. Без него шаг пропускается
  с пометкой, а не падает;
- переменные (vars) `EXPO_PUBLIC_GOOGLE_WEB_CLIENT_ID`, `EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID`,
  `EXPO_PUBLIC_GOOGLE_IOS_URL_SCHEME` — иначе в обновлении из CI вход через Google станет
  неактивным (в git этих значений нет). `EXPO_PUBLIC_API_URL` — если staging-бэкенд отличается
  от адреса в `.env.production`.

## Откат

Опубликовать предыдущий коммит заново (`git checkout <sha> && npm run update:preview`) или
`npx eas update:rollback`. Если обновление роняет приложение при старте, expo-updates сам
откатывается на прошлый рабочий бандл.
