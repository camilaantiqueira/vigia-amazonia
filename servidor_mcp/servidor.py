"""Servidor MCP do Vigia Amazônia: deixa assistentes de IA consultarem os dados do mapa.

O assistente lê o nome, a descrição e os parâmetros de cada ferramenta e decide sozinho
quando chamá-la. Por isso, os textos deste arquivo fazem parte do programa: mudar uma
descrição muda o comportamento do assistente.

Só leitura: nenhuma ferramenta grava, apaga ou usa chaves.

Rodar:  python servidor.py            (fica em http://127.0.0.1:8000/mcp)
"""
from __future__ import annotations

from typing import Annotated, Literal

import requests
import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

import dados

UF = Literal["AC", "AL", "AM", "AP", "BA", "CE", "MA", "PA", "PB", "PE", "PI", "RN", "RO", "RR", "SE", "TO"]

AVISO = ("Dados automáticos de satélite cruzados com bases públicas. As sobreposições são indícios para verificação. "
         "O satélite não vê através de nuvens, então ausência de detecção não garante ausência de fogo.")

mcp = MCPServer(
    "Vigia Amazônia",
    website_url="https://vigia-amazonia.org",
    instructions=(
        "Incêndios e terras no Norte e no Nordeste do Brasil, a partir de dados públicos (INPE, Funai, MMA, SFB, Ibama, SICAR). "
        "Ao responder, diga de quando são os dados. Trate as sobreposições como indícios: nunca afirme que um proprietário "
        "ou uma pessoa cometeu crime ou causou um incêndio."
    ),
)


class Incendio(BaseModel):
    municipio: str
    situacao: str
    gravidade: int = Field(description="0 a 100, medida só pelo fogo (atividade, extensão e crescimento). 50 ou mais é grave. Não considera o lugar.")
    prioridade_maxima: bool = Field(description="Grave E dentro de terra pública protegida ou de área embargada pelo Ibama.")
    novo: bool = Field(description="Primeira detecção nas últimas 6 horas.")
    onde: str = Field(description="Terra indígena, unidade de conservação, floresta pública, área embargada ou imóveis do CAR tocados pelo fogo.")
    area_ha: float
    area_estimada: bool = Field(description="Se verdadeiro, a área vem de satélites menos precisos e tende a ser maior que a real.")
    primeira_deteccao: str
    ultima_deteccao: str
    latitude: float
    longitude: float
    ver_no_mapa: str


class Contagem(BaseModel):
    ativos_ultimas_6h: int
    vistos_entre_6h_e_24h: int
    sem_deteccao_ha_mais_de_24h: int


class Resposta(BaseModel):
    lugar: str
    encontrados: int = Field(description="Total que atende aos filtros. A lista pode mostrar menos.")
    contagem: Contagem = Field(description="Todos os incêndios das últimas 48 h no lugar, sem o filtro de gravidade.")
    incendios: list[Incendio]
    dados_atualizados_em: str = Field(description="Horário em UTC. Brasília é UTC-3.")
    minutos_desde_a_atualizacao: int
    dados_atrasados: bool
    aviso: str

class Terras(BaseModel):
    terra_indigena: int
    unidade_de_conservacao: int = Field(description="Só as de domínio público, que não permitem imóvel privado.")
    floresta_nao_destinada: int

class ContagemTerras(BaseModel):
    incendios_ultimas_48h: Terras
    incendios_ultimos_3_dias: Terras
    incendios_ultimos_7_dias: Terras


class Resumo(BaseModel):
    total_incendios: int = Field(description="Incêndios das últimas 48 horas na área do mapa: Norte, Nordeste e arredores.")
    ativos: int = Field(description="Vistos por satélite nas últimas 6 horas.")
    novos: int = Field(description="Primeira detecção nas últimas 6 horas.")
    graves: int = Field(description="Gravidade 50 ou mais.")
    prioridade_maxima: int = Field(description="Graves E dentro de terra pública protegida ou de área embargada pelo Ibama.")
    terras: ContagemTerras = Field(description="Incêndios por tipo de terra. Não some os tipos: um incêndio pode estar em mais de um.")
    dados_atualizados_em: str = Field(description="Horário em UTC. Brasília é UTC-3.")
    aviso: str


@mcp.tool(
    title="Incêndios ativos",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
def incendios_ativos(
    municipio: Annotated[str | None, Field(description="Nome do município, com ou sem estado: 'Altamira' ou 'Altamira (PA)'. Vazio: toda a região.")] = None,
    uf: Annotated[UF | None, Field(description="Sigla do estado, para listar o estado inteiro ou separar municípios de mesmo nome.")] = None,
    incluir_recentes: Annotated[bool, Field(description="Inclui também os vistos pela última vez entre 6 e 24 horas atrás.")] = False,
    gravidade_minima: Annotated[int, Field(ge=0, le=100, description="Use 50 para ver só os graves.")] = 0,
    limite: Annotated[int, Field(ge=1, le=50, description="Quantos incêndios listar, do mais grave para o menos grave.")] = 10,
) -> Resposta:
    """Lista os incêndios no Norte e no Nordeste do Brasil vistos por satélite nas últimas 6 horas.

    Use para perguntas como "tem fogo em Altamira agora?" ou "quais os incêndios mais graves do Pará?".
    Se não houver nenhum ativo, olhe `contagem`: pode haver fogo visto há mais de 6 horas que ainda não apagou.
    Nesse caso, chame de novo com incluir_recentes=true antes de dizer que não há fogo.
    A gravidade mede só o fogo, não o lugar. Abaixo de 50, diga o número sem chamar de "baixa" ou "pouco importante",
    e destaque os incêndios em terra indígena ou outra área protegida, seja qual for a nota.
    Não cobre outras regiões do Brasil nem mais de 48 horas atrás."""
    try:
        nomes = dados.achar_municipios(dados.ler(dados.MUNICIPIOS), municipio, uf) if municipio and municipio.strip() else None
        colecao, status = dados.ler(dados.INCENDIOS), dados.ler(dados.STATUS)
    except dados.MunicipioDesconhecido as e:
        raise ToolError(str(e)) from e
    except (requests.RequestException, ValueError) as e:
        raise ToolError("Não consegui ler os dados do Vigia Amazônia agora. Tente de novo em alguns minutos.") from e

    minutos = dados.idade_minutos(status["atualizado_em"])
    return Resposta(
        lugar=", ".join(nomes) if nomes else uf or "Norte e Nordeste",
        **dados.buscar(colecao, nomes, None if nomes else uf, incluir_recentes, gravidade_minima, limite),
        dados_atualizados_em=status["atualizado_em"],
        minutos_desde_a_atualizacao=minutos,
        dados_atrasados=minutos > dados.ATRASO_MAX_MIN,
        aviso=AVISO,
    )

def montar_terras(janela: dict) -> Terras:
    return Terras(
        terra_indigena=janela["ti"],
        unidade_de_conservacao=janela["uc"],
        floresta_nao_destinada=janela["fp"],
    )


@mcp.tool(
    title="Resumo incêndios",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
def resumo_da_situacao() -> Resumo:
    """Resume a situação dos incêndios na área inteira do mapa (Norte, Nordeste e arredores), só com quantidades.

    Use para perguntas como "como está a situação hoje?" ou "quantos incêndios em terras indígenas esta semana?".
    Os totais são das últimas 48 horas. Por tipo de terra, há também 3 e 7 dias.
    Não separa por município nem por estado: para um lugar específico, ou para ver quais são os incêndios, use incendios_ativos."""
    
    try:
        status = dados.ler(dados.STATUS)
        janelas = dados.ler(dados.PROTEGIDAS)["janelas"]
    except (requests.RequestException, ValueError) as e:
        raise ToolError("Não consegui ler os dados do Vigia Amazônia agora. Tente de novo em alguns minutos.") from e

    return Resumo(
        total_incendios=status["incendios"],
        ativos=status["ativos_6h"],
        novos=status["novos_6h"],
        graves=status["graves"],
        prioridade_maxima=status["prioridade_maxima"],
        terras=ContagemTerras(
            incendios_ultimas_48h=montar_terras(janelas["48h"]),
            incendios_ultimos_3_dias=montar_terras(janelas["3d"]),
            incendios_ultimos_7_dias=montar_terras(janelas["7d"]),
        ),
        dados_atualizados_em=status["atualizado_em"],
        aviso=AVISO,
    )

class Ponto(BaseModel):
    terras_indigenas: list[str]
    unidades_de_conservacao: list[str]
    florestas_publicas: list[str] = Field(description="Nome e destinação.")
    embargos_ibama: list[str] = Field(description="Número do termo e data do embargo.")
    bases_atualizadas_em: str = Field(description="Quando o Vigia atualizou a cópia das bases, em UTC. Os limites na fonte podem ser mais antigos.")
    aviso: str


@mcp.tool(
    title="O que existe neste ponto",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
)
def o_que_existe_no_ponto(
    latitude: Annotated[float, Field(ge=-18.5, le=5.3, description="Em graus decimais. Ao sul do Equador é negativa: -3.2.")],
    longitude: Annotated[float, Field(ge=-74, le=-34.7, description="Em graus decimais, sempre negativa no Brasil: -52.2.")],
) -> Ponto:
    """Diz se um ponto do mapa fica em terra indígena, unidade de conservação, floresta pública ou área embargada pelo Ibama.

    Use com uma coordenada dada pela pessoa ou por outra ferramenta. Nunca invente a coordenada a partir do nome de um lugar.
    Não diz se há fogo: para isso, use incendios_ativos.
    Listas vazias querem dizer só que o ponto não está nessas quatro camadas, e não que a terra é privada ou sem proteção.
    Não consulta o CAR."""
    try:
        indigenas = dados.terras_no_ponto(dados.ler(dados.TERRAS_INDIGENAS), latitude, longitude)
        unidades = dados.terras_no_ponto(dados.ler(dados.UNIDADES), latitude, longitude)
        florestas = dados.terras_no_ponto(dados.ler(dados.FLORESTAS), latitude, longitude)
        embargos = dados.terras_no_ponto(dados.ler(dados.EMBARGOS), latitude, longitude)
        status = dados.ler(dados.STATUS_TERRAS)
    except (requests.RequestException, ValueError) as e:
        raise ToolError("Não consegui ler os dados do Vigia Amazônia agora. Tente de novo em alguns minutos.") from e

    return Ponto(
        terras_indigenas=[t["nome"] for t in indigenas],
        unidades_de_conservacao=[u["nome"] for u in unidades],
        florestas_publicas=[f"{f['nome'] or 'Sem nome'} ({f['destinacao']})" for f in florestas],
        embargos_ibama=[f"Termo {e['termo']}, de {e['data_embargo']}" for e in embargos],
        bases_atualizadas_em=status["atualizado_em"],
        aviso="Consulta automática a bases públicas, com limites simplificados. Perto das bordas, confira na fonte oficial.",
    )


if __name__ == "__main__":
    # O assistente mantém uma conexão aberta com o servidor. Sem um limite de tempo, o Ctrl+C
    # ficaria esperando essa conexão fechar; assim, o servidor desliga em até 2 segundos.
    uvicorn.run(mcp.streamable_http_app(), host="127.0.0.1", port=8000, timeout_graceful_shutdown=2)
