# Model providers

The assistant talks to its language model through one interface, `ModelProvider`
([backend/app/llm/base.py](../backend/app/llm/base.py)). Three implementations exist, and
`LLM_PROVIDER` picks one at startup:

| `LLM_PROVIDER` | Runs where | Model setting | Cost |
|---|---|---|---|
| `ollama` (default) | on this machine | `LLM_MODEL` (default `qwen3:1.7b`) | none per call |
| `anthropic` | Anthropic's API | `ANTHROPIC_MODEL` (default `claude-opus-5-5`) | per token |
| `openai` | OpenAI's API, or any OpenAI-compatible server (`OPENAI_BASE_URL`) | `OPENAI_MODEL` (required) | per token, or none |

Nothing else in the app changes with the provider. Decisions about money, accounts and
access are made in Python code, never by the model: refund and return eligibility, ticket
priority, order ownership and who can see what. The model classifies intent when the rules
and embeddings are unsure, and words policy answers from the retrieved documents. Every
answer still passes the same checks for citations, numbers and grounding.

## Privacy: what a cloud provider receives

With `ollama`, nothing leaves the machine. With `anthropic` or `openai`, the API receives:

- **Intent classification:** the customer's message, but only when the rules and embeddings
  couldn't classify it, and never when the message was flagged as an injection attempt.
- **Policy questions:** the question and up to four excerpts from the store's documents.

It never receives order data, account data, tool results or other customers' messages.
Answers about orders and refunds use fixed templates and don't go through the model at all.
The OpenAI provider sends `store: false`. The app logs a warning at startup when a cloud
provider is selected.

## Configuring

```powershell
# .env
LLM_PROVIDER=anthropic
ANTHROPIC_MODEL=claude-opus-5-5
ANTHROPIC_EFFORT=low
```

For credentials, sign in with `ant auth login`, or set `ANTHROPIC_API_KEY` (in the process
environment or in `.env`). For OpenAI, set `OPENAI_API_KEY` and `OPENAI_MODEL`, and set
`LLM_PRICE_INPUT_PER_MTOK` / `LLM_PRICE_OUTPUT_PER_MTOK` if you want cost in the reports.
The built-in price table covers only Claude models.

### Free: an OpenAI-compatible server

Set `OPENAI_BASE_URL` and the `openai` provider talks to any server that speaks the
OpenAI Chat Completions API instead. No key is needed for a local server. Ollama has one
built in, so this costs nothing:

```
LLM_PROVIDER=openai
OPENAI_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_MODEL=qwen3:4b
```

LM Studio, llama.cpp's `llama-server` and vLLM work the same way. With a base URL the
provider uses Chat Completions with JSON-schema output (`chat.completions.parse`) rather than
the Responses API, which most compatible servers don't implement. A reply cut off by the
token limit is an error, as with the other providers. The default for the whole project
stays `ollama`, so none of this is needed to run it for free.

## How the cloud providers differ inside

- **Structured output.** Both providers use the API's JSON-schema output mode (Anthropic
  `messages.parse(output_format=...)`, OpenAI `responses.parse(text_format=...)`). The reply
  is held to the same Pydantic schema the local model uses, and it's validated again.
  The Ollama provider gets the same guarantee from Ollama's `format` parameter, plus a retry.
- **No temperature.** Current Claude models and OpenAI reasoning models reject it. The
  caller's value is ignored for cloud providers.
- **Output budget floor.** The call sites ask for 30 tokens (intent) and 300 tokens
  (policy answer). That suits the visible answer, but these models think first, and the
  thinking counts against `max_tokens`. Cloud calls get at least
  `LLM_CLOUD_MIN_OUTPUT_TOKENS` (default 4096). `ANTHROPIC_EFFORT` controls how much the
  model thinks. `low` suits classification and short grounded answers.
- **Refusals and cut-off output become errors.** A Claude `refusal` stop, a `max_tokens`
  stop, an incomplete OpenAI response or a schema violation each raise `LLMResponseError`.
  The app already handles that case: it quotes the source, refuses, or offers a person. On
  Claude models that support it, the server-side refusal fallback is enabled
  (`ANTHROPIC_REFUSAL_FALLBACK`).
- **Health checks** look the model up in the provider's Models API, which uses no tokens.
  The result is cached for a minute.
- **Cost.** Each `ChatResult` carries `cost_usd`, computed from the token counts and
  [backend/app/llm/pricing.py](../backend/app/llm/pricing.py). The cost is 0 for Ollama and
  `None` for a model with no known price.

## Comparing providers on the evaluation suite

The 178-case suite runs unchanged on any provider. Cloud runs are billed, so start with one
category if you want to check cost first (`--only rag`).

```powershell
backend\.venv\Scripts\python evaluation\run_eval.py --modes llm,nollm               # local baseline
backend\.venv\Scripts\python evaluation\run_eval.py --modes llm --provider anthropic
backend\.venv\Scripts\python evaluation\run_eval.py --modes llm --provider openai --model <id>

backend\.venv\Scripts\python evaluation\compare_providers.py ^
    "evaluation\results\eval_v1_*_20261210*.json" --out docs\PROVIDER_COMPARISON.md
```

Each result file records the provider, model, effort, tokens and cost of every case. The
comparison table shows pass rate by category, intent accuracy, answer correctness, escalation
and injection results, latency (median and p95 per turn) and API cost per 1,000 turns.
