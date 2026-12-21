# Vigia Amazônia

Mapa público e aberto que reúne, num só lugar, focos de calor, incêndios, imóveis do CAR, terras indígenas, unidades de conservação, florestas públicas e embargos do Ibama no **Norte e no Nordeste** do Brasil.

**Site:** https://vigia-amazonia.org

> Projeto em construção. Todas as camadas usam dados públicos oficiais. O CAR está carregado em todos os estados do Norte e do Nordeste.

## O que o mapa mostra

- **Focos de calor** do INPE das últimas 48 h, atualizados a cada 30 minutos.
- **Terras indígenas, unidades de conservação, florestas públicas, embargos e CAR**: atualizados manualmente por enquanto. A data da última atualização aparece em cada camada do mapa ("atualizado em [data]").
- **Incêndios**: focos próximos agrupados num mesmo incêndio, com área, duração, situação (ativo, recente ou não detectado) e uma nota de gravidade de 0 a 100.
- **Onde cada incêndio está**: terra indígena, unidade de conservação, floresta pública, assentamento ambiental do Incra, área embargada pelo Ibama, imóvel do CAR e município.
- **Incêndios em destaque**: listas de prioridade máxima (graves em terra pública protegida ou área embargada), graves em imóveis privados, graves em terras identificadas, graves em terras sem identificação e incêndios novos.

## Metodologia

Como os dados são processados (agrupamento de focos em incêndios, gravidade, sobreposição do CAR com terras públicas, risco fundiário, simplificação dos desenhos e limitações) está em [docs/METODOLOGIA.md](docs/METODOLOGIA.md), com o arquivo e a função do código de cada etapa.

## Rodar no seu computador

Pré-requisitos: Python 3.12 (com [uv](https://docs.astral.sh/uv/) ou venv).

```bash
cp .env.example .env          # preencha as chaves do R2, ou deixe só SAIDA_LOCAL=saida
cd pipelines
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -r requirements.txt
python -m pytest -q           # testes
python -m fogo.main           # focos e incêndios
python -m territorios.main    # terras, UCs, florestas públicas, embargos e CAR (estados em CAR_UFS)
python -m common.enviar_r2    # envia a pasta saida/ para o R2 (use --simular para só ver o que mudaria)
python -m common.conferir --ufs MA,PI,CE   # focos de ontem por estado, para comparar com o BDQueimadas
```

## Avisos

- Sobreposições e alertas automáticos são **indícios para verificação**.
- O site não publica dados pessoais (nome, CPF ou CNPJ). Sobre os embargos do Ibama, só são usados a área, a data e o número do termo.
- Cada camada mostra a fonte, e o rodapé do mapa tem os links para os dados originais.

## Contato

Sugestões, correções ou dados errados no mapa: **contato@vigia-amazonia.org**

## Licença

Código: © 2026 Vigia Amazônia, **todos os direitos reservados** (veja `LICENSE`). O repositório é público para que qualquer pessoa possa ler o código e conferir como o mapa é feito, mas copiar, modificar ou reutilizar o código precisa de autorização: escreva para contato@vigia-amazonia.org.

Os dados pertencem às suas fontes (INPE, Funai, MMA/CNUC, SFB/CNFP, Ibama, SICAR, IBGE, EOX/Copernicus e outras) e seguem as licenças delas.
