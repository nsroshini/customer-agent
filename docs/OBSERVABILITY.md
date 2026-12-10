# Observability: tracing with Langfuse

[Langfuse](https://langfuse.com) is an open-source LLM observability tool. You can self-host
it for free or use Langfuse Cloud. When it's configured, the assistant sends one trace per
chat turn. When it isn't, the code does nothing: the SDK isn't even imported.

## What a trace contains

```
chat.turn  (agent)            intent, how it was decided (rules / embeddings / llm), risk,
│                             escalated?, tools used, cited sources, latency
├── llm.structured.IntentLLMGuess (generation)   model, tokens in/out, cost, latency
├── rag.retrieve (retriever)                      chunk ids, sources, similarity scores
├── llm.structured.GroundedAnswer (generation)   model, tokens, cost, latency
└── tool.order_status (tool)                      ok / error code
```

A failed model call is marked `ERROR` with the exception type. This includes timeouts,
refusals and schema violations. Model calls happen only when the rules and embeddings can't
decide, so traces also show how often the model is used at all.

## Privacy

By default, **no message text, prompts or model output are sent**. Traces carry metadata
only. The rest of the app never logs or audits chat text either. `LANGFUSE_CAPTURE_CONTENT=true`
adds the customer's message, the prompts (including retrieved document excerpts), the model's
replies and tool results. Turn it on only for a Langfuse instance you control.

Tracing can't break a request. If Langfuse is down or misconfigured, the error is logged once
and the turn completes normally (tested in `backend/tests/test_tracing.py`).

## Setup

1. Start Langfuse. To self-host, follow Langfuse's own Docker Compose guide
   (<https://langfuse.com/self-hosting/docker-compose>). It runs on http://localhost:3000. To
   use the cloud instead, create a free project at <https://cloud.langfuse.com>.
2. In Langfuse, create a project and an API key pair.
3. In `.env`:

   ```
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   LANGFUSE_HOST=http://localhost:3000     # or https://cloud.langfuse.com
   LANGFUSE_CAPTURE_CONTENT=false
   ```

4. Restart the API and send a chat message. The trace appears under **Tracing**. Traces are
   sent in batches and flushed on shutdown.

With Docker Compose (see [DEPLOYMENT.md](DEPLOYMENT.md)), set the same variables in `.env`.
If Langfuse runs on the host machine, use `LANGFUSE_HOST=http://host.docker.internal:3000`.

## Useful views

- **Cost and latency per model:** filter generations by `model`. Each generation has token
  usage and, for priced models, cost.
- **How often the model is needed:** compare the count of `chat.turn` traces with the count
  of `llm.structured.IntentLLMGuess` generations.
- **Escalations:** filter `chat.turn` on `metadata.escalated = true`.
- **Retrieval quality:** low `rag.retrieve` scores next to refused answers point to gaps in
  the knowledge base.
