# Локальный API NeoAI (совместим с OpenAI)

Адрес по умолчанию: `http://127.0.0.1:17861/v1`. Включение, порт, ключи и внешний доступ — «Настройки → Локальный API».

## Безопасность

* По умолчанию сервер слушает только `127.0.0.1`.
* Внешний доступ (`0.0.0.0`) включается отдельно и **требует API-ключа** (не короче 16 символов; кнопка «Создать ключ»).
* Если созданы ключи, они обязательны и для локальных запросов: `Authorization: Bearer <ключ>` или `X-Api-Key`.
* Запросы из браузера с заголовком `Origin`, которого нет в списке разрешённых, отклоняются (403) — посторонний сайт не сможет обращаться к вашему ИИ.

## Эндпоинты

| Метод | Путь | Описание |
|---|---|---|
| GET | `/v1/models` | Установленные модели + `auto` (+ модели Ollama, если запущен) |
| POST | `/v1/chat/completions` | Чат; `stream`, `tools`, `temperature`, `max_tokens`, `top_p`, `stop`, `seed`, `response_format`; изображения в `content` (`image_url` с data-URI) для мультимодальных моделей. `model: "auto"` — авто-выбор |
| POST | `/v1/embeddings` | Эмбеддинги (нужна модель эмбеддингов) |
| POST | `/v1/images/generations` | `prompt`, `n`, `size` (`1024x1024`), `negative_prompt`; ответ `b64_json` |
| POST | `/v1/audio/transcriptions` | multipart `file`, `language` |
| POST | `/v1/audio/speech` | `input`, `voice`, `speed` → WAV |

## Примеры

```bash
curl http://127.0.0.1:17861/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model":"auto","stream":true,"messages":[{"role":"user","content":"Привет"}]}'
```

Python (`openai`):

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:17861/v1", api_key="не-нужен-без-ключей")
print(client.chat.completions.create(model="auto", messages=[{"role": "user", "content": "Привет"}]).choices[0].message.content)
```

Java (плагин Paper/Spigot, `java.net.http`):

```java
var body = "{\"model\":\"auto\",\"messages\":[{\"role\":\"user\",\"content\":\"" + question + "\"}]}";
var req = HttpRequest.newBuilder(URI.create("http://127.0.0.1:17861/v1/chat/completions"))
    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(body)).build();
HttpClient.newHttpClient().sendAsync(req, HttpResponse.BodyHandlers.ofString())
    .thenAccept(r -> getLogger().info(r.body())); // не блокируйте главный поток сервера
```

IDE: в Continue / Cline / других клиентах OpenAI укажите Base URL `http://127.0.0.1:17861/v1` и модель `auto` (или id из `/v1/models`).

Telegram-бот: любой бот, поддерживающий OpenAI API (например, на `python-telegram-bot` + `openai`), с `base_url` выше.
