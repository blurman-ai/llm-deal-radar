# Прогон 20261204-172139

- модель: `deepseek-flash` (ключ платный, HTTP API; тариф off-peak)
- поиск: `searxng`
- время: 273.2 с
- запросов: 44 (сбоев 7)
- кандидатов: 211, загружено: 20, вызовов модели: 15
- предложений: подтверждено 10, без цитаты 2
- токены: {'input': 144078, 'output': 1095, 'reasoning': 0, 'input_cache_hit': 126336, 'input_cache_miss': 17742}, стоимость: $0.003697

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
| DeepSeek coding plan | grid:DeepSeek | 10 | bing, wiby |  |
| GLM unlimited | grid:GLM | 10 | bing |  |
| GLM % off | grid:GLM | 10 | bing, wiby |  |
| Kimi promo | grid:Kimi | 10 | bing, wiby |  |
| Kimi free | grid:Kimi | 10 | bing, wiby |  |
| MiniMax free until | grid:MiniMax | 5 | wiby |  |
| Qwen credits | grid:Qwen | 10 | bing |  |
| Qwen price cut | grid:Qwen | 10 | bing, wiby |  |
| SWE coding plan | grid:SWE | 2 | wiby |  |
| SWE off-peak | grid:SWE | 10 | wiby |  |
| Devin price cut | grid:Devin | 7 | wiby |  |
| Devin unlimited | grid:Devin | 8 | wiby |  |
| Cursor discount | grid:Cursor | 10 | wiby |  |
| Cursor credits | grid:Cursor | 10 | wiby |  |
| OpenCode % off | grid:OpenCode | 10 | bing, wiby |  |
| OpenCode discount | grid:OpenCode | 10 | bing |  |
| OpenRouter off-peak | grid:OpenRouter | 4 | wiby |  |
| OpenRouter unlimited tokens | grid:OpenRouter | 0 |  | search_engines_down |
| NVIDIA NIM unlimited tokens | grid:NVIDIA NIM | 10 | bing |  |
| NVIDIA NIM promo | grid:NVIDIA NIM | 10 | bing |  |
| Groq free | grid:Groq | 0 |  | search_engines_down |
| Groq coding plan | grid:Groq | 0 |  | search_engines_down |
| Google AI Studio unlimited | grid:Google AI Studio | 10 | bing, wiby |  |
| Google AI Studio % off | grid:Google AI Studio | 10 | bing, wiby |  |
| Mistral promo | grid:Mistral | 1 | wiby |  |
| Mistral free | grid:Mistral | 10 | bing, wiby |  |
| SambaNova free until | grid:SambaNova | 0 |  | search_engines_down |
| Cerebras credits | grid:Cerebras | 0 |  | search_engines_down |
| Cerebras price cut | grid:Cerebras | 0 |  | search_engines_down |
| Cloudflare Workers AI coding plan | grid:Cloudflare Workers AI | 8 | bing, wiby |  |
| Cloudflare Workers AI off-peak | grid:Cloudflare Workers AI | 10 | bing, wiby |  |
| Kilo price cut | grid:Kilo | 8 | wiby |  |
| Kilo unlimited | grid:Kilo | 3 | wiby |  |
| Cline discount | grid:Cline | 1 | wiby |  |
| Cline credits | grid:Cline | 4 | wiby |  |
| Codex % off | grid:Codex | 10 | bing, wiby |  |
| Codex discount | grid:Codex | 10 | bing, wiby |  |

## Кандидаты

| состояние | код | URL | предложений | причина |
|---|---|---|---|---|
| fetch_failed | fetch_empty_text | https://qwen.ai/home | 0 |  |
| verified |  | https://highlightsx.github.io/ | 1 |  |
| extracted |  | https://memalign.github.io/ | 0 |  |
| verified |  | https://opencagedata.com/sdks | 1 |  |
| extracted |  | http://pketh.org/ | 0 |  |
| extracted |  | https://www.system-rescue.org/Detailed-packages-list/ | 0 |  |
| verified |  | http://mynor.org/mycpu/index1.htm | 1 |  |
| extracted |  | http://www.dansdata.com/altindex.html | 0 |  |
| extracted |  | https://thomasokken.com/free42/ | 0 |  |
| extracted |  | https://jimbovard.com/ | 0 |  |
| verified |  | https://www.florin.ms/ | 1 |  |
| skipped | no_offer_words | https://www.deepseek.com/ | 0 |  |
| extracted |  | https://www.deepseek.com/en/platform/ | 0 |  |
| fetch_failed | fetch_empty_text | https://download.deepseek.com/ | 0 |  |
| fetch_failed | fetch_empty_text | https://z.ai/subscribe | 0 |  |
| fetch_failed | fetch_empty_text | https://z.ai/ | 0 |  |
| fetch_failed | fetch_empty_text | https://www.kimi.com/en | 0 |  |
| fetch_failed | fetch_empty_text | https://www.kimi.com/ | 0 |  |
| skipped | no_offer_words | https://chat.qwen.ai/ | 0 |  |
| fetch_failed | fetch_empty_text | https://qwen.ai/qwenchat | 0 |  |
| fetch_failed | fetch_empty_text | https://coder.qwen.ai/ | 0 |  |
| fetch_failed | fetch_empty_text | https://qwen.ai/blog?id=qwen3.8 | 0 |  |
| verified |  | https://opencode.ai/ | 3 |  |
| verified |  | https://opencode.ai/download | 2 |  |
| verified |  | https://console.opencode.ai/ | 3 |  |
| fetch_failed | fetch_empty_text | https://app.opencode.ai/ | 0 |  |
| skipped | no_offer_words | https://opencode.ai/fr | 0 |  |
| extracted |  | https://www.nvidia.com/ | 0 |  |
| skipped | no_offer_words | https://www.nvidia.com/fr-fr/drivers/ | 0 |  |
| skipped | no_offer_words | https://nvidianews.nvidia.com/ | 0 |  |
