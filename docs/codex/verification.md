# Verificação do sistema

Este checklist valida o código local sem criar sessões Colab, chamar NVIDIA/Ollama remotos ou fazer deploy. A suíte padrão não comprova disponibilidade de infraestrutura externa.

## Preparação

Use Python 3.12 ou superior e Java 21:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Não use o pacote não relacionado `colab-cli`; a dependência correta é `google-colab-cli`.

## Testes e análise estática

Na raiz do repositório:

```bash
FLEET_RUN_INTEGRATION=0 python -m pytest -o addopts='' -q
python -m ruff check .
python -m py_compile fleet_worker.py dashboard.py run_fleet_cli.py stop_all.py skill/colab_agent_fleet/scripts/*.py
for file in frontend/web/*.js; do node --check "$file" || exit 1; done
python skill/colab_agent_fleet/scripts/fleet_public_safety.py --scan .
git diff --check
```

Backend e pacote:

```bash
(cd backend && ./mvnw test && ./mvnw -DskipTests package)
python -m pip wheel . --no-deps --wheel-dir /tmp/colab-fleet-wheel
```

Os testes de `run_fleet.py` geram scripts remotos com e sem browser, nos modos NVIDIA e IA LOCAL, e executam `bash -n` em todas as quatro combinações. Nenhum script é enviado a uma VM durante esses testes.

## Painel com backend simulado

A validação de navegador deve usar um backend HTTP simulado e cobrir, sem criar runs reais:

1. login inválido e login válido;
2. seis painéis de máquina e Web Storage/cookies vazios;
3. missão, plano e confirmação somente após aprovação explícita;
4. cancelamento também com confirmação;
5. logs, saída completa e capturas autenticadas via URLs `blob:`;
6. conteúdo remoto tratado como texto, nunca como HTML;
7. logout limpando plano, logs, resultados e URLs de objetos;
8. respostas antigas descartadas depois de logout ou nova sessão;
9. novo login sem dados da sessão anterior;
10. ausência de erros JavaScript no console.

O proxy deve servir somente `frontend/web/` e `/api/`, com backend em loopback e `Cache-Control: no-cache` durante a troca de versões. O token Bearer fica somente em memória; `NVIDIA_API_KEY` nunca é incluída nos arquivos do navegador.

## Configuração de deploy

A validação estática do Compose não inicia containers:

```bash
NVIDIA_API_KEY=valor-sintetico FLEET_API_TOKEN=token-sintetico \
  docker compose -f deploy/compose.yaml --env-file /dev/null config --quiet
```

Build local das imagens, quando desejado:

```bash
NVIDIA_API_KEY=valor-sintetico FLEET_API_TOKEN=token-sintetico \
  docker compose -f deploy/compose.yaml --env-file /dev/null build
```

Esses valores são exclusivamente placeholders de validação. Não use `.env` real em comandos que possam aparecer em logs ou relatórios.

## Limites das evidências

- Três testes de integração externa ficam desabilitados por padrão. `FLEET_RUN_INTEGRATION=1` é opt-in e ainda exige autorização específica; não basta existir uma chave no ambiente.
- Não execute uma fleet real como parte do checklist de publicação de código.
- O scanner interno e scanners independentes reduzem risco, mas não garantem ausência universal de segredos. Revise também o diff e o histórico que será publicado.
- Testes com mocks não comprovam GPU, autenticação Colab, modelos NVIDIA/Ollama, CAPTCHA, ações de browser ou comportamento de infraestrutura real.
- Não reinicie o backend durante uma run ativa; o catálogo de runs é mantido em memória.
