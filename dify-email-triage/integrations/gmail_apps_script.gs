/**
 * MWS Model Hub (clef-flash) + Dify — Интеграция с Gmail (Google Apps Script)
 *
 * Поддерживает два режима работы (можно использовать любой или оба):
 *
 *   РЕЖИМ A (рекомендуемый — Pull из Gmail):
 *     Функция `processInboxWithDify()` запускается по триггеру каждые 1–5 минут:
 *     1. Ищет письма в Inbox без ярлыка `MWS/Обработано`.
 *     2. Извлекает From, Subject, Body, Message-ID и служебные заголовки.
 *     3. Вызывает Dify Workflow API (`POST /v1/workflows/run`).
 *     4. Вешает ярлык из ответа Dify (`MWS/КП`, `MWS/Поддержка`, `MWS/Жалоба`,
 *        `MWS/Ручной разбор`, `MWS/Спам`, `MWS/Пропущено`) и `MWS/Обработано`.
 *     5. Если `should_forward === "yes"`, пересылает письмо на `target_mailbox`
 *        с `replyTo` исходного отправителя (и защитой от петли).
 *
 *   РЕЖИМ B (Push Webhook ИЗ Dify):
 *     Функция `doPost(e)` разворачивается как Web App (Deploy → New deployment → Web app).
 *     Полученный URL указывается в переменной `MAIL_DISPATCH_WEBHOOK_URL` в Dify,
 *     а секрет — в `MAIL_DISPATCH_TOKEN`.
 *
 * НАСТРОЙКА СЕКРЕТОВ:
 *   В редакторе Apps Script откройте: Project Settings → Script Properties и добавьте:
 *     - DIFY_WORKFLOW_URL   : https://dify.example.ru/v1/workflows/run
 *     - DIFY_API_KEY        : app-xxxxxxxxxxxxxxxxxxxxxxxx (API-ключ приложения в Dify)
 *     - DISPATCH_TOKEN      : произвольный длинный секрет (нужен только для Режима B)
 *     - DRY_RUN             : "true" (для теста без реальной пересылки) или "false"
 *     - MAX_THREADS_PER_RUN : "10" (опционально)
 */

const PROCESSED_LABEL = "MWS/Обработано";
const ERROR_LABEL = "MWS/Ошибка";

function getProp_(key, fallback) {
  const val = PropertiesService.getScriptProperties().getProperty(key);
  return val !== null && val !== "" ? val : fallback;
}

function getOrCreateLabel_(name) {
  let label = GmailApp.getUserLabelByName(name);
  if (!label) {
    label = GmailApp.createLabel(name);
  }
  return label;
}

function extractHeadersJson_(message) {
  const interesting = [
    "Auto-Submitted",
    "Precedence",
    "X-Auto-Response-Suppress",
    "X-MWS-Triage-Routed",
    "List-Unsubscribe",
    "Reply-To",
  ];
  const headers = {};
  interesting.forEach(function (h) {
    try {
      const v = message.getHeader(h);
      if (v) headers[h] = v;
    } catch (e) {
      // Игнорируем отсутствующие заголовки
    }
  });
  return JSON.stringify(headers);
}

/**
 * РЕЖИМ A: Периодический разбор входящих писем Gmail через Dify Workflow API.
 * Назначьте триггер: Triggers → Add Trigger → processInboxWithDify → Time-driven → Every 5 minutes.
 */
function processInboxWithDify() {
  const difyUrl = getProp_("DIFY_WORKFLOW_URL", "");
  const difyApiKey = getProp_("DIFY_API_KEY", "");
  const dryRun = getProp_("DRY_RUN", "true").toLowerCase() === "true";
  const maxThreads = parseInt(getProp_("MAX_THREADS_PER_RUN", "10"), 10);

  if (!difyUrl || !difyApiKey) {
    throw new Error("Задайте DIFY_WORKFLOW_URL и DIFY_API_KEY в Script Properties!");
  }

  const processedLabel = getOrCreateLabel_(PROCESSED_LABEL);
  const errorLabel = getOrCreateLabel_(ERROR_LABEL);

  // Ищем непрочитанные письма во Входящих, ещё не обработанные скриптом
  const query = 'in:inbox is:unread -label:"' + PROCESSED_LABEL + '"';
  const threads = GmailApp.search(query, 0, maxThreads);

  Logger.log("Найдено цепочек к обработке: " + threads.length);

  threads.forEach(function (thread) {
    const messages = thread.getMessages();
    const msg = messages[messages.length - 1]; // Последнее сообщение в цепочке

    const fromEmail = msg.getFrom() || "";
    const subject = msg.getSubject() || "(без темы)";
    const body = (msg.getPlainBody() || "").substring(0, 15000);
    const messageId = msg.getHeader("Message-ID") || msg.getId();
    const headersJson = extractHeadersJson_(msg);

    const payload = {
      inputs: {
        from_email: fromEmail,
        subject: subject,
        body: body,
        message_id: messageId,
        headers_json: headersJson,
      },
      response_mode: "blocking",
      user: "gmail-apps-script",
    };

    try {
      const resp = UrlFetchApp.fetch(difyUrl, {
        method: "post",
        contentType: "application/json",
        headers: {
          Authorization: "Bearer " + difyApiKey,
        },
        payload: JSON.stringify(payload),
        muteHttpExceptions: true,
      });

      const code = resp.getResponseCode();
      const text = resp.getContentText();
      if (code < 200 || code >= 300) {
        Logger.log("Dify HTTP " + code + " для " + messageId + ": " + text.substring(0, 400));
        thread.addLabel(errorLabel);
        return;
      }

      const parsed = JSON.parse(text);
      const outputs = (parsed.data && parsed.data.outputs) || {};

      const route = outputs.route || "manual_review";
      const gmailLabelName = outputs.gmail_label || "MWS/Ручной разбор";
      const targetMailbox = outputs.target_mailbox || "";
      const shouldForward = String(outputs.should_forward || "no").toLowerCase() === "yes";
      const forwardSubject = outputs.forward_subject || ("[MWS] " + subject);
      const forwardBody = outputs.forward_body || body;

      // Вешаем ярлык маршрута
      thread.addLabel(getOrCreateLabel_(gmailLabelName));

      // Пересылаем письмо, если это рабочее обращение (не спам и не автоответчик)
      if (shouldForward && targetMailbox) {
        if (dryRun) {
          Logger.log(
            "[DRY_RUN] Переслали бы письмо (" + route + ") -> " + targetMailbox + " | " + forwardSubject
          );
        } else {
          GmailApp.sendEmail(targetMailbox, forwardSubject, forwardBody, {
            replyTo: fromEmail,
            name: "MWS Email Triage Bot",
          });
          Logger.log("[SENT] (" + route + ") -> " + targetMailbox + " | " + forwardSubject);
        }
      } else {
        Logger.log("[NO_FORWARD] route=" + route + " | " + subject);
      }

      // Помечаем обработанным, чтобы никогда не обрабатывать повторно
      thread.addLabel(processedLabel);
      thread.markRead();
    } catch (err) {
      Logger.log("Исключение при обработке " + messageId + ": " + err);
      thread.addLabel(errorLabel);
    }
  });
}

/**
 * РЕЖИМ B: Web App endpoint для вызова ИЗ Dify (узел «9. Отправка в Gmail / шлюз»).
 * Ожидает JSON из `build_dispatch.dispatch_payload_json` и заголовок/поле токена.
 */
function doPost(e) {
  try {
    const expectedToken = getProp_("DISPATCH_TOKEN", "");
    const raw = (e && e.postData && e.postData.contents) || "{}";
    const data = JSON.parse(raw);

    // В Google Apps Script пользовательские HTTP-заголовки недоступны в e.headers,
    // поэтому при необходимости передавайте token в query-параметре ?token=...
    const paramToken = (e && e.parameter && e.parameter.token) || "";
    if (expectedToken && paramToken !== expectedToken) {
      return ContentService.createTextOutput(
        JSON.stringify({ ok: false, error: "unauthorized" })
      ).setMimeType(ContentService.MimeType.JSON);
    }

    const dryRun = getProp_("DRY_RUN", "false").toLowerCase() === "true";
    const to = data.to || "";
    const subject = data.subject || "(без темы)";
    const body = data.body || "";
    const replyTo = data.reply_to || "";

    if (!to) {
      return ContentService.createTextOutput(
        JSON.stringify({ ok: false, error: "missing_to" })
      ).setMimeType(ContentService.MimeType.JSON);
    }

    if (!dryRun) {
      GmailApp.sendEmail(to, subject, body, {
        replyTo: replyTo || undefined,
        name: "MWS Email Triage Bot",
      });
    }

    return ContentService.createTextOutput(
      JSON.stringify({ ok: true, dry_run: dryRun, to: to, route: data.route || "" })
    ).setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(
      JSON.stringify({ ok: false, error: String(err) })
    ).setMimeType(ContentService.MimeType.JSON);
  }
}
