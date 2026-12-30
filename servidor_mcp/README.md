# Servidor MCP do Vigia Amazônia

Deixa assistentes de IA, como o Claude, consultarem os dados do mapa. MCP (*Model Context Protocol*) é o padrão que
permite ao assistente descobrir as ferramentas de um servidor e chamá-las sozinho.

```
pergunta → assistente → incendios_ativos(municipio="Altamira") → arquivos públicos do Vigia → resposta
```

O servidor só lê os arquivos que o robô já publica em `dados.vigia-amazonia.org`. Não grava nada, não usa chaves e não
chama nenhuma IA.

## Ferramentas

| Ferramenta | Responde |
|---|---|
| `incendios_ativos` | Incêndios vistos por satélite nas últimas 6 h (ou 24 h), por município, estado ou na região inteira |

## Arquivos

- `dados.py`: baixa, guarda por alguns minutos e filtra os dados. Não depende de MCP.
- `servidor.py`: descreve as ferramentas para o assistente e formata a resposta.
- `tests/`: testes sem internet, passando pelo protocolo MCP.

## Rodar no seu computador

```bash
cd servidor_mcp
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -r requirements.txt
python -m pytest -q      # testes
python servidor.py       # fica em http://127.0.0.1:8000/mcp
```

Em outro terminal, conecte o Claude Code e confira:

```bash
claude mcp add --transport http vigia http://127.0.0.1:8000/mcp
claude mcp list
```

## Decisões

- **Município errado dá erro com sugestões**, em vez de "nenhum incêndio", que seria uma resposta falsa.
- **A resposta traz a contagem de todas as fases.** Assim o assistente não diz "não há fogo" quando há fogo visto há 8 horas.
- **Toda resposta diz de quando são os dados** e avisa se o robô estiver atrasado.
- **Indício, não acusação:** a resposta leva um aviso, e as instruções proíbem atribuir crime ou autoria.
