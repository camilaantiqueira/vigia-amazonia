# Metodologia do Vigia Amazônia

Este documento explica, em detalhe técnico, de onde vêm os dados do mapa e todo o
processamento feito sobre eles: limpeza, agrupamento de focos em incêndios, cálculo de
gravidade, cruzamento com terras e imóveis, risco fundiário e simplificação dos desenhos.
Cada seção indica o arquivo e a função do código onde aquilo acontece, para quem quiser
conferir ou reproduzir.

> **Sobreposições e alertas automáticos são indícios para verificação.** O mapa cruza
> bases públicas oficiais; ele não substitui a análise dos órgãos responsáveis.

## Sumário

1. [Arquitetura](#1-arquitetura)
2. [Fontes de dados](#2-fontes-de-dados)
3. [Focos de calor](#3-focos-de-calor)
4. [De focos a incêndios](#4-de-focos-a-incêndios)
5. [Gravidade dos incêndios](#5-gravidade-dos-incêndios)
6. [Onde está cada incêndio](#6-onde-está-cada-incêndio)
7. [Listas e tabela do painel](#7-listas-e-tabela-do-painel)
8. [Terras e áreas protegidas](#8-terras-e-áreas-protegidas)
9. [CAR: limpeza, sobreposição e risco fundiário](#9-car-limpeza-sobreposição-e-risco-fundiário)
10. [Tratamento dos desenhos (geometrias)](#10-tratamento-dos-desenhos-geometrias)
11. [Sistemas de coordenadas](#11-sistemas-de-coordenadas)
12. [Organização dos arquivos publicados](#12-organização-dos-arquivos-publicados)
13. [Privacidade](#13-privacidade)
14. [Limitações conhecidas](#14-limitações-conhecidas)

---

## 1. Arquitetura

| Parte | O que faz | Onde roda | Frequência |
|---|---|---|---|
| `pipelines/fogo/` | baixa os focos do INPE e mantém 48 h (e um histórico de 7 dias) | nuvem (Google Cloud Run) | a cada 30 min |
| `pipelines/incendios/` | agrupa focos em incêndios, calcula gravidade e cruza com as terras | nuvem, logo depois do `fogo` | a cada 30 min |
| `pipelines/territorios/` | baixa e processa terras indígenas, UCs, florestas públicas, embargos, CAR e limites do IBGE | computador do mantenedor | manual (a data aparece em cada camada) |
| `site/index.html` | mapa (MapLibre + PMTiles), listas, tabela, busca e fichas | navegador de quem visita | — |

Os resultados ficam em um armazenamento público, servido em
`dados.vigia-amazonia.org`. O site não tem servidor próprio: o navegador lê os arquivos
direto do armazenamento.

## 2. Fontes de dados

Todas públicas e oficiais. Os endereços estão no código:

| Dado | Fonte | Onde no código |
|---|---|---|
| Focos de calor (arquivos de 10 min e diários) | INPE, Programa Queimadas | `fogo/main.py`: `URL_BASE`, `URL_DIARIO` |
| Terras indígenas | Funai (GeoServer) | `territorios/main.py`: `FONTES["ti"]` |
| Unidades de conservação | MMA, CNUC | `territorios/main.py`: `FONTES["uc"]` |
| Florestas públicas | Serviço Florestal Brasileiro, CNFP | `territorios/main.py`: `FONTES["fp"]` |
| Imóveis do CAR | SICAR (GeoServer/WFS) | `territorios/car_wfs.py`: `URL_WFS` |
| Áreas embargadas | Ibama (Pamgia) | `territorios/embargos_ibama.py`: `URL` |
| Limites de estados e municípios | IBGE (API de malhas) | `territorios/limites_estados.py`, `territorios/municipios_com_fogo.py` |
| Mapas de fundo | Sentinel-2 cloudless 2023 (EOX) e OpenStreetMap | `site/index.html`: `BASES` |

**Cache de downloads** (`territorios/`): para não sobrecarregar as fontes, arquivos já
baixados são reaproveitados por até 30 dias (terras, UCs, florestas, municípios) e 7 dias
(embargos e CAR). A data exibida no mapa ("atualizado em") é a do processamento.

## 3. Focos de calor

**Arquivo:** `pipelines/fogo/main.py`

Um foco de calor é um pixel de imagem de satélite com temperatura bem acima dos vizinhos.
O INPE publica um arquivo novo a cada 10 minutos com os focos que acabou de processar, de
todos os satélites. A cada execução, o robô:

1. lista os arquivos de 10 minutos e baixa os que ainda não tem (`executar`);
2. lê cada CSV (`ler_csv`), descartando linhas sem coordenada ou data válida;
3. mantém só os focos dentro do recorte geográfico (`common/limites.py`, `no_recorte`).
   O padrão é um retângulo largo que cobre a Amazônia Legal, o Nordeste e faixas de
   fronteira (oeste −74,0°, sul −18,5°, leste −34,7°, norte 5,3°);
4. remove duplicados (mesma posição arredondada a 5 casas, satélite e horário) e mantém
   só as últimas **48 h** (`juntar`);
5. atualiza um **histórico de 7 dias**, compacto, usado nas colunas de 3 e 7 dias da
   tabela (`atualizar_historico`). Se o histórico ainda não cobre a semana, os dias que
   faltam são preenchidos com os arquivos diários do INPE, uma única vez
   (`completar_historico`). Se algum dia não puder ser baixado, a semana continua marcada
   como incompleta ("coletando") até a próxima tentativa.

### Satélites e sensores

A função `tipo_sensor` (`incendios/main.py`) separa os focos em três grupos, porque o
tamanho do pixel muda a interpretação:

| Grupo | Satélites | Pixel | Uso no cálculo |
|---|---|---|---|
| `viirs` | Suomi-NPP, NOAA-20, NOAA-21 (sensor VIIRS) | 375 m | medir a extensão |
| `1km` | Aqua e Terra (MODIS), NOAA e METOP (AVHRR) | ~1 km | detectar e confirmar |
| `geo` | GOES, MSG/Meteosat (geoestacionários) | ~2 km | detectar cedo e acompanhar |

## 4. De focos a incêndios

**Arquivo:** `pipelines/incendios/main.py`, funções `agrupar`, `medir` e `_desenhar`

Um mesmo fogo aparece em vários pixels vizinhos e é visto de novo a cada satélite que
passa. Contar focos infla os números (tipicamente ~20 mil focos correspondem a ~6 mil
incêndios em 48 h). Por isso os focos são agrupados.

### Regras de ligação (`agrupar`)

As coordenadas são convertidas para metros (EPSG:5880, ver seção 11). Dois focos *i* e *j*
pertencem ao mesmo incêndio se **qualquer** uma das condições valer:

- **Fogo se espalhando:** distância ≤ 0,75 × (pixel*i* + pixel*j*) **e** diferença de
  tempo ≤ **24 h** (`JANELA_LIGACAO_H`). Exemplos: dois focos VIIRS se ligam até 562,5 m;
  dois geoestacionários, até 3 km.
- **Mesmo lugar:** os dois caem no mesmo quadradinho de **375 m** da grade fixa **e** a
  diferença de tempo é ≤ **48 h** (`JANELA_MESMO_LUGAR_H`). Satélites não enxergam através
  de nuvem espessa; sem essa regra, um fogo que continuou queimando sob um dia de nuvens
  viraria dois incêndios.

A ligação é transitiva (se A liga com B e B com C, os três são um incêndio). A
implementação usa *union-find* (classe `_Grupos`) e uma grade de busca espacial para
comparar cada foco só com os vizinhos próximos, em vez de todos com todos.

### Extensão e área (`medir`)

- A extensão é o **número de células de 375 m queimando**, e não o número de focos.
- Só os focos **VIIRS** marcam células, por serem os mais precisos.
- Se o incêndio não teve nenhuma detecção VIIRS, a extensão usa células de **1 km** a
  partir dos outros sensores, e a ficha avisa que a **área é estimada** (tende a ficar
  maior que a real).
- Área (ha) = células × (lado da célula em m / 100)².
- O desenho do incêndio no mapa é a união das células (`_desenhar`).

Também são calculados: primeira e última detecção, duração, satélites que viram o fogo,
número de focos e células novas nas últimas 6 h.

### Passagens do satélite (`passagens_viirs`, `passou_depois`)

Para ajudar a interpretar um fogo que "sumiu", estima-se quantas passagens do VIIRS
cobriram o lugar depois da última detecção. Uma passagem é uma sequência de focos do mesmo
satélite VIIRS sem pausa maior que 20 min; considera-se que a faixa do satélite (~3.000 km)
cobriu o incêndio se algum foco da passagem caiu a até 500 km dele. A passagem que fez a
última detecção não conta (margem de 15 min). É uma estimativa: sem passagem, o fogo pode
continuar sem ser visto; com passagem e sem detecção, ele pode ter apagado ou estar sob
nuvens ou fumaça.

## 5. Gravidade dos incêndios

**Arquivo:** `pipelines/incendios/main.py`, funções `gravidade`, `pontos_ativo`, `_escala`

Nota de **0 a 100**, medida **só pelo fogo**, nunca pelo tipo de terra:

| Componente | Pontos | Regra |
|---|---|---|
| Ativo | até **35** | 35 se visto nas últimas 6 h; cai linearmente até 15 em 24 h e até 0 em 48 h (sem degrau) |
| Extensão | até **40** | 40 × log(1 + células) / log(1 + 100); 100 células ≈ 14 km² |
| Crescimento | até **25** | 25 × log(1 + células novas em 6 h) / log(1 + 20) |

A escala logarítmica cresce rápido no começo: diferencia bem incêndios pequenos e médios,
sem deixar os gigantes dominarem a nota.

- **Grave:** gravidade ≥ **50** (`GRAVIDADE_ALTA`).
- **NOVO:** primeira detecção nas últimas 6 h.
- **Fase:** ativo (≤ 6 h desde a última detecção), recente (≤ 24 h), não detectado (> 24 h).

## 6. Onde está cada incêndio

**Arquivo:** `pipelines/incendios/main.py`, função `contexto`

O desenho de cada incêndio é cruzado (interseção espacial) com:

- terras indígenas;
- UCs de domínio público e as demais UCs (ver seção 8);
- florestas públicas não destinadas, de propriedade não identificada e destinadas;
- assentamentos ambientais do Incra (PDS, PAE, PAEX, PAF), reconhecidos pelo nome entre as
  florestas destinadas (`ASSENTAMENTO_AMBIENTAL`);
- áreas embargadas pelo Ibama;
- imóveis do CAR (quantos o incêndio toca e quantos deles estão sobre terra pública);
- municípios do IBGE.

O contexto **não altera a gravidade**. Ele gera o texto "onde" da ficha e a marcação de
**prioridade máxima**: incêndio **grave** em terra indígena, UC de domínio público,
floresta pública não destinada ou de propriedade não identificada, assentamento ambiental
ou área embargada. A prioridade não depende do CAR, então vale também onde o CAR ainda não
foi carregado.

Quando o fogo não toca nenhuma terra identificada nem imóvel do CAR, a ficha diz
"Situação da terra não verificada", e onde o CAR não foi carregado, "CAR não carregado
nesta região". O mapa não adivinha de quem é a terra.

**Leitura eficiente do CAR:** o robô lê só os blocos do CAR que tocam a região dos focos
(`mascara_dos_focos` e `ler_car_dos_estados`, ver seção 12).

## 7. Listas e tabela do painel

### Listas de incêndios em destaque

**Arquivo:** `site/index.html`, trecho que começa com `// as listas 1 a 4 são exclusivas`

As listas 1 a 4 são exclusivas (cada incêndio entra na primeira em que se encaixa):

1. **Prioridade máxima:** `prioridade_maxima` verdadeiro (seção 6);
2. **Graves e ativos em imóveis privados:** grave (≥ 50) e ativo, tocando imóvel do CAR;
3. **Graves e ativos em terras identificadas:** grave e ativo, em floresta pública
   destinada ou em UC que permite imóvel privado;
4. **Graves e ativos em terras sem identificação:** os demais graves e ativos;
5. **Novos (últimas 20 h):** todos os que começaram nas últimas 20 h, inclusive os que já
   aparecem nas listas acima.

### Tabela "Onde estão os incêndios"

**Arquivo:** `pipelines/incendios/main.py`, funções `categorias` e `contar_onde`; saída
`incendios/terras_protegidas.json`

Cada incêndio entra em uma **única** categoria, na primeira que se aplica:

1. **Terras públicas protegidas:** terra indígena, UC de domínio público ou floresta
   pública não destinada (as áreas onde o PL 4450/2021 proibiria o CAR). As linhas de
   detalhe (TI, UC, floresta) podem somar mais que o total, porque um incêndio pode tocar
   duas delas;
2. **Imóveis privados (CAR):** toca imóvel do CAR, fora das áreas acima;
3. **Outras terras identificadas:** floresta pública destinada ou de propriedade não
   identificada, assentamento ambiental, UC que permite imóvel privado ou área embargada;
4. **Sem identificação ou CAR não carregado:** nenhuma das anteriores.

As quatro somam o total. Janelas:

- **48 h:** exatamente os incêndios do mapa (`incendios.geojson`);
- **3 e 7 dias:** os focos da semana são agrupados uma vez, com as mesmas regras da
  seção 4. Para cada janela, cada incêndio é redesenhado só com os focos daquele período e
  cruzado com as camadas. Enquanto o histórico não cobre a janela inteira, a coluna mostra
  "coletando".

## 8. Terras e áreas protegidas

**Arquivo:** `pipelines/territorios/main.py`

Cada fonte usa nomes de colunas diferentes; as funções `padronizar_ti`, `padronizar_uc`,
`padronizar_fp`, `padronizar_emb` e `padronizar_car` deixam tudo em um formato único.

### Unidades de conservação (`regime_uc`)

| Regime | Categorias | Leitura |
|---|---|---|
| Proíbe imóvel privado | parques, reservas biológicas, estações ecológicas, florestas nacionais/estaduais, reservas extrativistas, de desenvolvimento sustentável e de fauna | domínio público: imóvel privado dentro é indício forte |
| Pode ter (verificar) | monumento natural, refúgio de vida silvestre | terra particular é possível se o uso for compatível |
| Permite imóvel privado | APA, ARIE, RPPN | terra particular é permitida, com regras |

A classificação usa a categoria e o nome, sem acentos e em maiúsculas.

### Florestas públicas (`padronizar_fp`)

Pelo tipo do Cadastro Nacional de Florestas Públicas: **A** = destinada, **B** = não
destinada, **C** = propriedade não identificada (`DESTINACAO_POR_TIPO`).

## 9. CAR: limpeza, sobreposição e risco fundiário

**Arquivo:** `pipelines/territorios/main.py`

### Limpeza (`padronizar_car`)

- Cadastros com situação **Cancelado** são removidos.
- Imóveis repetidos (o mesmo código em páginas ou arquivos diferentes) contam uma vez.
- Situação (Ativo, Pendente, Suspenso) e tipo (imóvel rural, assentamento, território
  tradicional) são traduzidos para texto legível.

Por isso o número de imóveis no mapa é menor que o total baixado do SICAR.

O processamento é feito em lotes de páginas (`preparar_car_em_lotes`, variável
`CAR_LOTE_PAGINAS`) para caber na memória de um computador comum.

### Sobreposição (`sobreposicao_ha`, `cruzar_car`)

Para cada imóvel, calcula-se quantos **hectares** caem dentro de:

- terra indígena;
- UC de domínio público;
- floresta pública não destinada (tipo B);
- UC "verificar" e UC "permite" (só para informação e risco menor);
- área embargada (só informação, não entra no risco).

O cálculo é feito em metros (EPSG:5880): interseção exata dos polígonos, soma por imóvel,
limitada à área do imóvel (camadas sobrepostas entre si não contam duas vezes).

**Sobreposições pequenas de borda são ignoradas:** menos de **1 ha** ou menos de **1 %**
da área do imóvel (`_relevante`). Elas costumam ser só diferença de desenho entre bases.

> Sobreposição entre dois imóveis do CAR é muito comum (herança, venda, posse e
> propriedade, erro de desenho e, em alguns casos, grilagem) e **não** entra no risco:
> o mapa não consegue separar os casos legítimos dos irregulares.

### Risco fundiário (0 a 40)

Vale a sobreposição mais grave, **sem somar**:

| Pontos | Situação |
|---|---|
| **40** | sobre terra indígena, UC de domínio público ou floresta pública não destinada |
| **25** | sobre monumento natural ou refúgio de vida silvestre |
| **15** | dentro de APA, ARIE ou RPPN |
| **0** | nenhuma das anteriores |

O risco fundiário é separado da gravidade do fogo: os dois aparecem lado a lado.

### Mancha de risco (`grade_risco`)

Para a visão de longe, os imóveis com risco são contados em quadradinhos de 0,02°
(~2 km), separando risco alto (40) de médio (15–25). Imóveis de risco 40 pesam 3 vezes
mais no mapa de calor. A mancha mostra **concentração de cadastros**, não o tamanho das
áreas.

## 10. Tratamento dos desenhos (geometrias)

**Arquivo:** `pipelines/territorios/main.py`, funções `recortar_e_simplificar` e `arredondar`

1. **Recorte** ao retângulo da região (seção 3).
2. **Correção** de polígonos inválidos (bordas que se cruzam, pontos repetidos, buracos
   fora da área) com `make_valid`, que mantém a área coberta.
3. **Simplificação** (algoritmo de Douglas–Peucker, preservando a topologia): remove
   pontos que se afastam menos que a tolerância da reta entre os vizinhos.

   | Camada | Tolerância | Aproximadamente |
   |---|---|---|
   | CAR e embargos | 0,0001° | 11 m |
   | Terras indígenas e UCs | 0,0005° | 55 m |
   | Florestas públicas | 0,001° | 110 m |

4. Nova correção, porque a simplificação pode criar pequenos cruzamentos.
5. **Arredondamento** das coordenadas em ~1 m (5 casas decimais).

**Efeito nas sobreposições:** as sobreposições do CAR são calculadas com os desenhos já
simplificados. Na borda, a linha pode estar deslocada até a tolerância da camada. O limite
de 1 ha / 1 % da seção 9 existe também para absorver esse efeito; sobreposições grandes
não são afetadas de forma relevante.

## 11. Sistemas de coordenadas

- **EPSG:4326** (latitude e longitude, em graus): formato de entrada das fontes e de saída
  para o mapa.
- **EPSG:5880** (SIRGAS 2000 / Brasil Policônica, em metros): usado em todos os cálculos de
  distância e área (agrupamento de focos, células de 375 m, hectares de sobreposição).
  Graus não são uma medida de distância constante (1° de longitude encolhe longe do
  Equador), por isso as contas são feitas em metros.

## 12. Organização dos arquivos publicados

- **PMTiles:** as camadas grandes (terras, CAR, incêndios) são publicadas em PMTiles, um
  formato de "quadradinhos" de mapa em que o navegador baixa só o pedaço visível
  (requisições HTTP com `Range`).
- **Blocos do CAR** (`common/car_blocos.py`): os imóveis de cada estado também são
  guardados em blocos de 0,25° × 0,25° (~28 × 28 km perto do Equador). O robô de incêndios
  lê só os blocos que tocam a região dos focos.
- **Busca do CAR** (`publicar_busca_car`): um arquivo por município, baixado só quando a
  pessoa pesquisa.
- **Cobertura do CAR** (`cobertura_municipios`): contorno aproximado de cada município com
  CAR carregado, para o site dizer onde o CAR existe.
- **Cache:** focos e incêndios ficam no máximo 5 minutos no cache do navegador; as demais
  camadas, 1 hora.

## 13. Privacidade

- O mapa não mostra nome, CPF ou CNPJ de ninguém.
- Nos embargos do Ibama, os campos com nome do autuado, CPF/CNPJ, nome do imóvel,
  localização descrita, descrição do termo e número do processo **nem são pedidos** à
  fonte. Se vierem mesmo assim, são apagados (`territorios/embargos_ibama.py`,
  `_sem_dados_pessoais`). Ficam só área, data e número do termo.
- Do CAR, ficam o código, a situação, o tipo, o município e as datas, que já são públicos
  na consulta do SICAR.

## 14. Limitações conhecidas

- **Focos de calor não são todos os incêndios:** satélites não enxergam através de nuvens
  espessas, e fogos pequenos ou rasteiros sob a copa podem não ser detectados. Também
  pode haver focos que não são incêndio florestal (queima controlada, indústria).
- **Atraso:** o INPE publica os focos com algum atraso após a passagem do satélite, e o
  robô roda a cada 30 min.
- **CAR autodeclarado:** o desenho do imóvel é feito pelo próprio declarante, e a maioria
  dos cadastros não foi analisada pelos órgãos estaduais. O CAR não prova posse nem
  propriedade.
- **CAR parcial:** só os estados listados no mapa têm CAR carregado. Fora deles, um
  incêndio em imóvel privado aparece como "sem identificação".
- **Territórios quilombolas** ainda não estão no mapa.
- **Simplificação dos desenhos** (seção 10) pode criar ou esconder sobreposições muito
  pequenas na borda das áreas.
- **Bases com datas diferentes:** cada fonte é atualizada no seu próprio ritmo; uma terra
  recém-demarcada ou um embargo novo pode demorar a aparecer.
