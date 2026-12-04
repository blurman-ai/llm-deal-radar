# Прогон 20261204-184116-searxng

- модель: `deepseek-flash` (ключ платный, HTTP API; тариф off-peak)
- поиск: `searxng`
- время: 297.8 с
- запросов: 44 (сбоев 4)
- кандидатов: 263, загружено: 32, вызовов модели: 18
- сигналов без страницы: 0
- предложений: подтверждено 34, без цитаты 1
- токены модели: {'input': 70802, 'output': 2968, 'reasoning': 0, 'input_cache_hit': 44409, 'input_cache_miss': 26393}, $0.005873
- стоимость: поиск $0.0, загрузка $0.021, всего $0.026873

## Запросы

| запрос | откуда | результатов | движки | сбой |
|---|---|---|---|---|
| free unlimited tokens coding agent | general | 10 | bing, wiby |  |
| LLM API free tier credits | general | 10 | bing, wiby |  |
| coding agent unlimited plan promo | general | 0 |  | search_engines_down |
| free LLM API no credit card | general | 10 | bing, wiby |  |
| LLM API price cut discount | general | 10 | bing, wiby |  |
| free tokens developer promo | general | 8 | bing, wiby |  |
| DeepSeek free | grid:DeepSeek | 10 | bing, wiby |  |
| GLM free | grid:GLM | 10 | bing, wiby |  |
| Kimi free | grid:Kimi | 10 | bing, wiby |  |
| MiniMax free | grid:MiniMax | 10 | wiby |  |
| Qwen free | grid:Qwen | 10 | bing, wiby |  |
| SWE free | grid:SWE | 10 | wiby |  |
| Devin free | grid:Devin | 10 | wiby |  |
| Cursor free | grid:Cursor | 10 | bing, wiby |  |
| OpenCode free | grid:OpenCode | 10 | bing, wiby |  |
| OpenRouter free | grid:OpenRouter | 10 | bing, wiby |  |
| NVIDIA NIM free | grid:NVIDIA NIM | 10 | bing |  |
| Groq free | grid:Groq | 10 | bing |  |
| Google AI Studio free | grid:Google AI Studio | 10 | bing, wiby |  |
| Mistral free | grid:Mistral | 10 | bing, wiby |  |
| SambaNova free | grid:SambaNova | 0 |  | search_engines_down |
| Cerebras free | grid:Cerebras | 10 | bing, wiby |  |
| Cloudflare Workers AI free | grid:Cloudflare Workers AI | 10 | bing, wiby |  |
| Kilo free | grid:Kilo | 10 | wiby |  |
| Cline free | grid:Cline | 10 | wiby |  |
| Codex free | grid:Codex | 10 | bing, wiby |  |
| Claude Code free | grid:Claude Code | 10 | bing, wiby |  |
| Gemini CLI free | grid:Gemini CLI | 10 | bing, wiby |  |
| DeepSeek unlimited | grid:DeepSeek | 10 | bing, wiby |  |
| GLM unlimited | grid:GLM | 10 | bing |  |
| Kimi unlimited | grid:Kimi | 10 | bing, wiby |  |
| MiniMax unlimited | grid:MiniMax | 1 | wiby |  |
| Qwen unlimited | grid:Qwen | 10 | bing, wiby |  |
| SWE unlimited | grid:SWE | 1 | wiby |  |
| Devin unlimited | grid:Devin | 8 | wiby |  |
| Cursor unlimited | grid:Cursor | 10 | bing, wiby |  |
| OpenCode unlimited | grid:OpenCode | 10 | bing, wiby |  |
| OpenRouter unlimited | grid:OpenRouter | 10 | bing |  |
| NVIDIA NIM unlimited | grid:NVIDIA NIM | 10 | bing |  |
| Groq unlimited | grid:Groq | 0 |  | search_engines_down |
| Google AI Studio unlimited | grid:Google AI Studio | 10 | bing, wiby |  |
| Mistral unlimited | grid:Mistral | 10 | bing, wiby |  |
| SambaNova unlimited | grid:SambaNova | 0 |  | search_engines_down |
| Cerebras unlimited | grid:Cerebras | 10 | bing |  |

## Кандидаты

| состояние | код | URL | предложений | причина |
|---|---|---|---|---|
| verified |  | https://www.layer3labs.io/guides/groq-pricing | 6 |  |
| verified |  | https://itsfree.ai/provider/groq/ | 1 |  |
| skipped | no_offer_words | https://qwen.ai/home | 0 |  |
| verified |  | https://openrouter.ai/openrouter | 7 |  |
| extracted |  | https://openrouter.ai/openrouter/free | 0 |  |
| verified |  | https://highlightsx.github.io/ | 1 |  |
| extracted |  | https://memalign.github.io/ | 0 |  |
| verified |  | https://opencagedata.com/sdks | 1 |  |
| extracted |  | http://pketh.org/ | 0 |  |
| verified |  | https://robertblinov.net/ | 10 |  |
| extracted |  | https://thomasokken.com/free42/ | 0 |  |
| skipped | no_offer_words | https://www.deepseek.com/ | 0 |  |
| extracted |  | https://www.deepseek.com/en/platform/ | 0 |  |
| fetch_failed | fetch_api_http_403+fetch_empty_text | https://download.deepseek.com/ | 0 |  |
| verified |  | https://z.ai/subscribe | 4 |  |
| fetch_failed | fetch_api_empty_text+fetch_empty_text | https://z.ai/ | 0 |  |
| fetch_failed | fetch_api_empty_text+fetch_empty_text | https://www.kimi.com/en | 0 |  |
| fetch_failed | fetch_api_empty_text+fetch_empty_text | https://www.kimi.com/ | 0 |  |
| skipped | no_offer_words | https://chat.qwen.ai/ | 0 |  |
| unverified |  | https://qwen.ai/qwenchat | 1 |  |
| skipped | no_offer_words | https://cursor.com/ | 0 |  |
| skipped | no_offer_words | https://cursor.com/download | 0 |  |
| extracted |  | https://custom-cursor.com/ | 0 |  |
| verified |  | https://opencode.ai/ | 2 |  |
| verified |  | https://opencode.ai/download | 2 |  |
| skipped | no_offer_words | https://console.opencode.ai/ | 0 |  |
| skipped | no_offer_words | https://openrouter.ai/ | 0 |  |
| extracted |  | https://www.nvidia.com/ | 0 |  |
| skipped | no_offer_words | https://www.nvidia.com/fr-fr/drivers/ | 0 |  |
| skipped | no_offer_words | https://nvidianews.nvidia.com/ | 0 |  |
| skipped | no_offer_words | https://groq.com/ | 0 |  |
| fetch_failed | fetch_api_empty_text+fetch_empty_text | https://console.groq.com/keys | 0 |  |
| extracted |  | https://console.groq.com/docs/api-reference | 0 |  |
| skipped | no_offer_words | https://groq.com/platform | 0 |  |
| skipped | no_offer_words | https://mistral.ai/fr/ | 0 |  |
| skipped | no_offer_words | https://mistral.ai/fr/products/vibe/ | 0 |  |
| fetch_failed | fetch_api_http_404+fetch_http_403 | https://chat.mistral.ai/login | 0 |  |
| fetch_failed | fetch_api_empty_text+fetch_empty_text | https://v2.auth.mistral.ai/login | 0 |  |
| fetch_failed | fetch_api_http_404+fetch_http_403 | https://chat.mistral.ai/ | 0 |  |
| skipped | no_offer_words | https://www.cerebras.ai/ | 0 |  |

## Сигналы лент без страницы

| дата | издание | заголовок |
|---|---|---|
