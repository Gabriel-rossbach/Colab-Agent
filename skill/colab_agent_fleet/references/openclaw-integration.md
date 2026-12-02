# Referência de integração com o OpenClaw

## Plugin: web-search

### Instalação (plugin local)
```bash
# Criar a estrutura do plugin
mkdir -p /root/openclaw-plugins/web-search/src

# Escrever os arquivos do plugin (veja skill/colab_agent_fleet/scripts/ para o modelo)
# package.json, tsconfig.json, src/index.ts, src/duckduckgo-search.d.ts

# Build
cd /root/openclaw-plugins/web-search
npm install duckduckgo-search
npm run plugin:build

# Instalar
openclaw plugins install /root/openclaw-plugins/web-search --force --accept-capabilities
```

### Estrutura do plugin
```typescript
// src/index.ts
import { Type } from "typebox";
import { defineToolPlugin } from "openclaw/plugin-sdk/tool-plugin";

export default defineToolPlugin({
  id: "web-search",
  name: "Web Search",
  description: "Adiciona ferramentas de busca web ao OpenClaw via DuckDuckGo.",
  tools: (tool) => [
    tool({
      name: "web_search",
      description: "Busca na web via DuckDuckGo e retorna resultados.",
      parameters: Type.Object({
        query: Type.String({ description: "String da consulta de busca." }),
        max_results: Type.Optional(Type.Integer({ minimum: 1, maximum: 20 })),
      }),
      execute: async ({ query, max_results = 5 }) => {
        const { DDGS } = await import("duckduckgo-search");
        const ddgs = new DDGS();
        return await ddgs.text(query, { max_results });
      },
    }),
  ],
});
```

## Configuração do gateway

### Para agent exec embutido (rápido, sem rede)
```bash
# Não precisa de gateway para --local-model-lean
openclaw agent exec "prompt" --model nvidia/nemotron-3.5-lightning-30b-a3b --local-model-lean
```

### Para ferramentas de plugin (exige gateway)
```bash
# Defina OPENCLAW_GATEWAY_TOKEN com um valor aleatório local antes de iniciar.
openclaw gateway run --dev --force --allow-unconfigured \
  --auth token --token "$OPENCLAW_GATEWAY_TOKEN" --bind loopback --port 18789 &

# Health-check usando o token do ambiente
openclaw health

# Execução via gateway na build 2026.11.10
openclaw agent --agent main --message "Use web_search para..." \
  --model nvidia/nemotron-3.5-lightning-30b-a3b
```

### Flags do gateway explicadas
| Flag | Finalidade |
|------|------------|
| `--dev` | Config de dev + workspace se faltar |
| `--force` | Mata o listener existente na porta |
| `--allow-unconfigured` | Pula a checagem de gateway.mode |
| `--auth token` | Exige o token compartilhado também na conexão do agente |
| `--token` | Define o token; por padrão também pode usar `OPENCLAW_GATEWAY_TOKEN` |
| `--bind loopback` | Só 127.0.0.1 (sem exposição externa) |

## Modos de agent exec

| Modo | Flag | Gateway | Ferramentas | Velocidade |
|------|------|---------|-------------|------------|
| Embutido (lean) | `--local-model-lean` | Não | Só core | Mais rápido |
| Embutido (full) | (nenhuma) | Não | Todas as locais | Rápido |
| Via gateway | (default) | Sim | Todas (incl. plugins) | Mais lento |

**A fleet usa**: embutido lean pela velocidade, mas **o gateway precisa estar rodando** para as ferramentas de plugin (web_search).

## Configuração dos NVIDIA NIMs

```bash
openclaw config set models.providers.nvidia.baseUrl "https://integrate.api.nvidia.com/v1"
openclaw config set models.providers.nvidia.api "openai-completions"
openclaw config set agents.defaults.model "nvidia/nemotron-3.5-lightning-30b-a3b"
openclaw config set agents.defaults.timeoutSeconds 1800

# Auth (uma vez por sessão)
echo "$NVIDIA_API_KEY" | openclaw models auth paste-api-key --provider nvidia
```

## Problemas comuns

| Problema | Correção |
|----------|----------|
| `web_search is disabled` | Gateway não está rodando OU plugin não instalado OU plugin não habilitado |
| `plugin tool name conflict` | Vários plugins registram a mesma ferramenta; aceite o conflito ou renomeie |
| `SQLite offline maintenance` | Aguarde ou reinicie o gateway; espace os disparos |
| `gateway.mode missing` | `openclaw config set gateway.mode local` ou use `--allow-unconfigured` |
| `auth required for plugins.enable` | Configure um token local e use `--auth token --token "$OPENCLAW_GATEWAY_TOKEN"`; não exponha o gateway sem auth |
| `No API provider registered for api: ollama` | O OpenClaw 2026.11.6 não registra esse provider nativo nesta instalação. Use `api: "openai-completions"` e `baseUrl: "http://127.0.0.1:11434/v1"`; o Ollama expõe a API OpenAI-compatível nesse endpoint. |
| `CUDA error: out of memory` na T4 | Verifique `nvidia-smi --query-compute-apps`: filhos `llama-server` de reinícios anteriores podem permanecer na VRAM. Mate `llama-server` junto com `ollama serve` no setup/cleanup. Use 16384 tokens e desabilite `memory-core`; 32768 também excede a memória. |
| `Context overflow: prompt too large` com Ollama nativo | `contextWindow` é só metadado nesse caminho. Defina `contextTokens` ou `params.num_ctx` no modelo, alinhe `OLLAMA_CONTEXT_LENGTH` e reduza os schemas com `tools.allow`. |

## Config do agente (agents/openai.yaml)
```yaml
model: "nvidia/nemotron-3.5-lightning-30b-a3b"
provider: "nvidia"
temperature: 0.2
max_tokens: 4096
execution:
  mode: "local"
  lean: true
  timeout_seconds: 1800
```
