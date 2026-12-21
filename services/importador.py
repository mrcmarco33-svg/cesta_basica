import pandas as pd

from services.supabase_client import obter_supabase
from services import cadastro
from database.database import obter_periodo_ativo_id


ABA_COLABORADORES = "BANCO DE DADOS"
ABA_DEMITIDOS = "Cesta demitidos"

COLUNAS_COLABORADORES = [
    "ID Mat",
    "Mat",
    "Nome",
    "Setor",
    "Cesta Normal",
    "Cesta Especial",
    "Perde",
    "Confirmação de retirada",
    "Data e Hora retirada",
]

# Aba de desligados: só CHAPA é obrigatória. Aceita um título acima do
# cabeçalho e nomes de coluna sem diferença de maiúsculas/acentos.
COLUNAS_DEMITIDOS = [
    "CHAPA",
]

SINONIMOS_DEMITIDOS = {
    "CHAPA": {"chapa", "matricula", "mat"},
    "NOME": {"nome", "nomecompleto", "colaborador"},
    "CESTA NORMAL": {"cestanormal", "normal"},
    "CESTA ESPECIAL": {"cestaespecial", "especial"},
    "OBSERVACOES": {"observacoes", "observacao", "obs"},
    "Retirado": {"retirado", "confirmacaoderetirada"},
    "Data e Hora": {"dataehora", "dataehoraretirada", "datahora"},
}


def chave_nome(valor):
    """'CESTA ESPECIAL', 'Cesta especial ' e 'cesta_especial' viram 'cestaespecial'."""
    import unicodedata

    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return "".join(c for c in texto.lower() if c.isalnum())


def encontrar_aba(nomes_abas, nome_padrao, palavras_alternativas=()):
    alvo = chave_nome(nome_padrao)
    for nome in nomes_abas:
        if chave_nome(nome) == alvo:
            return nome
    for nome in nomes_abas:
        chave = chave_nome(nome)
        if any(palavra in chave for palavra in palavras_alternativas):
            return nome
    return None


def ler_aba_demitidos(excel, aba):
    """Lê a aba de desligados achando a linha do cabeçalho (até a 10ª linha),
    porque a planilha pode ter um título como "DESLIGADOS QUE RECEBERÃO..."
    na primeira linha. Devolve o DataFrame com colunas padronizadas."""
    bruto = pd.read_excel(excel, sheet_name=aba, header=None, dtype=str)

    linha_cabecalho = None
    for indice in range(min(10, len(bruto))):
        valores = {chave_nome(v) for v in bruto.iloc[indice].tolist()}
        if valores & SINONIMOS_DEMITIDOS["CHAPA"]:
            linha_cabecalho = indice
            break

    if linha_cabecalho is None:
        return pd.DataFrame()

    nomes = []
    for valor in bruto.iloc[linha_cabecalho].tolist():
        chave = chave_nome(valor)
        padrao = next(
            (campo for campo, sinonimos in SINONIMOS_DEMITIDOS.items() if chave in sinonimos),
            str(valor),
        )
        nomes.append(padrao)

    df = bruto.iloc[linha_cabecalho + 1:].copy()
    df.columns = nomes
    df = df.loc[:, ~pd.Index(nomes).duplicated()]
    return df.dropna(how="all").reset_index(drop=True)


# ============================================================
# UTILITÁRIOS
# ============================================================

def dividir_em_lotes(lista, tamanho=500):
    for indice in range(0, len(lista), tamanho):
        yield lista[indice: indice + tamanho]


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def normalizar_texto(valor):
    if valor is None:
        return None

    if pd.isna(valor):
        return None

    texto = str(valor).strip()

    if not texto or texto.lower() == "nan":
        return None

    return texto


def normalizar_matricula_texto(valor):
    texto = normalizar_texto(valor)

    if texto is None:
        return None

    if texto.endswith(".0"):
        try:
            texto = str(int(float(texto)))
        except Exception:
            pass

    return texto


def normalizar_numero_busca(valor):
    texto = normalizar_texto(valor)

    if texto is None:
        return None

    try:
        return int(float(texto))
    except Exception:
        return None


def normalizar_id_cracha(valor):
    return normalizar_numero_busca(valor)


def normalizar_quantidade(valor):
    texto = normalizar_texto(valor)

    if texto is None:
        return 0

    texto_upper = texto.upper()

    if texto_upper in [
        "SIM",
        "S",
        "YES",
        "X",
        "TRUE",
        "1",
    ]:
        return 1

    if texto_upper in [
        "NÃO",
        "NAO",
        "N",
        "NO",
        "FALSE",
        "0",
    ]:
        return 0

    try:
        return int(float(texto.replace(",", ".")))
    except Exception:
        return 0


# ============================================================
# VALIDAÇÕES
# ============================================================

def validar_colunas(df, colunas, nome_aba):
    erros = []

    for coluna in colunas:
        if coluna not in df.columns:
            erros.append(
                f'A aba "{nome_aba}" não possui a coluna obrigatória: {coluna}'
            )

    return erros


def verificar_duplicidade_id_mat(df):
    erros = []
    encontrados = {}

    for indice, linha in df.iterrows():
        id_mat = normalizar_id_cracha(
            linha.get("ID Mat")
        )

        matricula = normalizar_matricula_texto(
            linha.get("Mat")
        )

        if id_mat is None:
            continue

        if id_mat in encontrados:
            erros.append(
                "ID Mat duplicado na planilha: "
                f"{id_mat}. Matrículas envolvidas: "
                f"{encontrados[id_mat]} e {matricula}."
            )
        else:
            encontrados[id_mat] = matricula

    return erros


def verificar_conflitos_banco(registros, periodo_id):
    cliente = obter_supabase()

    erros = []
    mapa_id_matricula = {}

    for registro in registros:
        id_mat = registro.get("id_mat")

        if id_mat is None:
            continue

        mapa_id_matricula[id_mat] = registro.get("matricula")

    if not mapa_id_matricula:
        return erros

    ids = list(mapa_id_matricula.keys())
    existentes = []

    for lote in dividir_em_lotes(ids, 500):
        resposta = (
            cliente
            .table("colaboradores")
            .select("id,id_mat,matricula,nome,periodo_id")
            .eq("periodo_id", periodo_id)
            .in_("id_mat", lote)
            .execute()
        )

        existentes.extend(
            resposta.data or []
        )

    for existente in existentes:
        id_mat = existente.get("id_mat")

        matricula_existente = str(
            existente.get("matricula")
        )

        matricula_nova = str(
            mapa_id_matricula.get(id_mat)
        )

        if matricula_existente != matricula_nova:
            erros.append(
                "Conflito de crachá no período ativo: "
                f"ID Mat {id_mat} já pertence à matrícula "
                f"{matricula_existente} ({existente.get('nome')}) "
                f"e não pode ser usado para a matrícula {matricula_nova}."
            )

    return erros


# ============================================================
# PREPARAÇÃO DOS DADOS
# ============================================================

def preparar_colaboradores(df, periodo_id):
    registros = []
    erros = []

    for indice, linha in df.iterrows():
        matricula = normalizar_matricula_texto(
            linha.get("Mat")
        )

        if not matricula:
            continue

        registro = {
            "periodo_id": periodo_id,
            "id_mat": normalizar_id_cracha(
                linha.get("ID Mat")
            ),
            "matricula": matricula,
            "matricula_num": normalizar_numero_busca(
                linha.get("Mat")
            ),
            "nome": normalizar_texto(
                linha.get("Nome")
            ),
            "setor": normalizar_texto(
                linha.get("Setor")
            ),
            "cesta_normal": normalizar_quantidade(
                linha.get("Cesta Normal")
            ),
            "cesta_especial": normalizar_quantidade(
                linha.get("Cesta Especial")
            ),
            "perde": normalizar_texto(
                linha.get("Perde")
            ),
            "confirmacao_retirada": normalizar_texto(
                linha.get("Confirmação de retirada")
            ),
            "data_hora_retirada": normalizar_texto(
                linha.get("Data e Hora retirada")
            ),
        }

        registros.append(registro)

    return registros, erros


def preparar_demitidos(df, periodo_id):
    """Desligados com a quantidade de cestas de cada um.

    - Com colunas CESTA NORMAL / CESTA ESPECIAL: usa o que está escrito
      (vazio = 0; SIM ou X = 1).
    - Planilha antiga, sem essas colunas: 1 cesta normal para cada um.
    Retorna (registros, avisos).
    """
    registros = []
    avisos = []
    tem_quantidade = "CESTA NORMAL" in df.columns or "CESTA ESPECIAL" in df.columns

    for indice, linha in df.iterrows():
        chapa = normalizar_matricula_texto(
            linha.get("CHAPA")
        )

        if not chapa:
            continue

        if tem_quantidade:
            cesta_normal = normalizar_quantidade(linha.get("CESTA NORMAL"))
            cesta_especial = normalizar_quantidade(linha.get("CESTA ESPECIAL"))
        else:
            cesta_normal, cesta_especial = 1, 0

        nome = normalizar_texto(linha.get("NOME"))

        if cesta_normal <= 0 and cesta_especial <= 0:
            avisos.append(
                f"Desligado {chapa} ({nome or 'sem nome'}) está sem cesta "
                "normal nem especial na planilha: o terminal vai negar."
            )

        registros.append(
            {
                "periodo_id": periodo_id,
                "chapa": chapa,
                "chapa_num": normalizar_numero_busca(linha.get("CHAPA")),
                "nome": nome,
                "cesta_normal": cesta_normal,
                "cesta_especial": cesta_especial,
                "observacoes": normalizar_texto(linha.get("OBSERVACOES")),
                "retirado": normalizar_texto(linha.get("Retirado")),
                "data_hora": normalizar_texto(linha.get("Data e Hora")),
            }
        )

    return registros, avisos


# ============================================================
# BUSCAS AUXILIARES
# ============================================================

def buscar_colaboradores_existentes_periodo(matriculas, periodo_id):
    cliente = obter_supabase()
    mapa = {}

    for lote in dividir_em_lotes(matriculas, 500):
        resposta = (
            cliente
            .table("colaboradores")
            .select(
                "id,matricula,id_mat,periodo_id,"
                "confirmacao_retirada,data_hora_retirada"
            )
            .eq("periodo_id", periodo_id)
            .in_("matricula", lote)
            .execute()
        )

        for registro in resposta.data or []:
            mapa[str(registro.get("matricula"))] = registro

    return mapa


def buscar_crachas_periodos_anteriores(matriculas, periodo_id):
    cliente = obter_supabase()
    mapa = {}

    for lote in dividir_em_lotes(matriculas, 500):
        resposta = (
            cliente
            .table("colaboradores")
            .select("matricula,id_mat,periodo_id")
            .lt("periodo_id", periodo_id)
            .not_.is_("id_mat", "null")
            .in_("matricula", lote)
            .order("periodo_id", desc=True)
            .execute()
        )

        for registro in resposta.data or []:
            matricula = str(registro.get("matricula"))

            if matricula not in mapa:
                mapa[matricula] = registro.get("id_mat")

    return mapa


# ============================================================
# GRAVAÇÃO EM LOTE
# ============================================================

def salvar_colaboradores(registros, periodo_id):
    """Grava a lista do período. Retorna um dicionário com os totais."""
    info = {
        "total": 0,
        "retiradas_preservadas": 0,
        "crachas_do_cadastro": 0,
        "crachas_duplicados_removidos": [],
    }

    if not registros:
        return info

    cliente = obter_supabase()

    matriculas = [
        registro["matricula"]
        for registro in registros
    ]

    existentes_periodo = buscar_colaboradores_existentes_periodo(
        matriculas,
        periodo_id,
    )

    crachas_anteriores = buscar_crachas_periodos_anteriores(
        matriculas,
        periodo_id,
    )

    cadastro_permanente = cadastro.mapa_por_matriculas(matriculas)

    payload = []
    origem_cracha = {}

    for registro in registros:
        item = dict(registro)

        matricula = str(
            item.get("matricula")
        )

        existente = existentes_periodo.get(
            matricula
        )

        permanente = cadastro_permanente.get(matricula) or {}

        # Prioridade do crachá:
        # 1. cadastro permanente do app (atualizado pelo terminal);
        # 2. crachá já gravado neste período;
        # 3. coluna ID Mat da planilha;
        # 4. crachá usado em período anterior.
        if permanente.get("id_cracha") is not None:
            item["id_mat"] = int(permanente["id_cracha"])
            origem_cracha[matricula] = "CADASTRO"
            info["crachas_do_cadastro"] += 1
        elif existente and existente.get("id_mat") is not None:
            item["id_mat"] = existente.get("id_mat")
            origem_cracha[matricula] = "PERIODO"
        elif item.get("id_mat") is not None:
            origem_cracha[matricula] = "PLANILHA"
        elif matricula in crachas_anteriores:
            item["id_mat"] = crachas_anteriores[matricula]
            origem_cracha[matricula] = "ANTERIOR"

        # Proteção contra reimportação no meio da entrega: se o banco já
        # registrou a retirada, a planilha nunca apaga essa informação.
        # Sem isso, quem já retirou voltava a ficar PENDENTE.
        if existente and normalizar_texto(
            existente.get("confirmacao_retirada")
        ):
            item["confirmacao_retirada"] = existente.get("confirmacao_retirada")
            item["data_hora_retirada"] = existente.get("data_hora_retirada")
            info["retiradas_preservadas"] += 1

        payload.append(item)

    # Um mesmo crachá não pode ficar com duas pessoas no período.
    # Fica com quem tem a origem mais confiável; os demais ficam sem crachá
    # e o terminal pedirá o cadastro quando digitarem a matrícula.
    prioridade = {"CADASTRO": 0, "PERIODO": 1, "PLANILHA": 2, "ANTERIOR": 3}
    donos = {}

    for item in payload:
        id_mat = item.get("id_mat")
        if id_mat is None:
            continue
        atual = donos.get(id_mat)
        p_item = prioridade.get(origem_cracha.get(str(item["matricula"])), 9)
        if atual is None or p_item < prioridade.get(
            origem_cracha.get(str(atual["matricula"])), 9
        ):
            donos[id_mat] = item

    for item in payload:
        id_mat = item.get("id_mat")
        if id_mat is not None and donos.get(id_mat) is not item:
            info["crachas_duplicados_removidos"].append(
                f"Crachá {id_mat} removido da matrícula {item['matricula']} "
                f"(já pertence à matrícula {donos[id_mat]['matricula']})."
            )
            item["id_mat"] = None

    for lote in dividir_em_lotes(payload, 500):
        (
            cliente
            .table("colaboradores")
            .upsert(
                lote,
                on_conflict="periodo_id,matricula",
            )
            .execute()
        )

        info["total"] += len(lote)

    return info


def salvar_demitidos(registros, periodo_id):
    """Grava os desligados do período. Quem já retirou pelo terminal
    continua como retirado mesmo se a planilha for importada de novo."""
    if not registros:
        return {"total": 0, "retiradas_preservadas": 0}

    cliente = obter_supabase()
    existentes = {}

    for lote in dividir_em_lotes([r["chapa"] for r in registros], 500):
        resposta = (
            cliente
            .table("demitidos")
            .select("chapa,retirado,data_hora")
            .eq("periodo_id", periodo_id)
            .in_("chapa", lote)
            .execute()
        )
        for linha in resposta.data or []:
            existentes[str(linha.get("chapa"))] = linha

    preservadas = 0
    payload = []

    for registro in registros:
        item = dict(registro)
        existente = existentes.get(item["chapa"])

        if existente and normalizar_texto(existente.get("retirado")):
            item["retirado"] = existente.get("retirado")
            item["data_hora"] = existente.get("data_hora")
            preservadas += 1

        payload.append(item)

    total = 0

    for lote in dividir_em_lotes(payload, 500):
        try:
            cliente.table("demitidos").upsert(
                lote,
                on_conflict="periodo_id,chapa",
            ).execute()
        except Exception as erro:
            if "cesta_" in str(erro) or "observacoes" in str(erro):
                raise RuntimeError(
                    "O banco ainda não tem as colunas de cesta dos desligados. "
                    "Rode o arquivo sql/004_desligados.sql no SQL Editor do Supabase "
                    "e importe de novo."
                ) from erro
            raise

        total += len(lote)

    return {"total": total, "retiradas_preservadas": preservadas}


# ============================================================
# IMPORTAÇÃO PRINCIPAL
# ============================================================

def importar_excel(caminho_arquivo, usuario=None):
    resultado = {
        "colaboradores": 0,
        "demitidos": 0,
        "erros": [],
        "avisos": [],
        "retiradas_preservadas": 0,
        "crachas_do_cadastro": 0,
        "cadastro_sincronizado": 0,
    }

    try:
        periodo_id = obter_periodo_ativo_id()

        excel = pd.ExcelFile(
            caminho_arquivo
        )

        aba_colaboradores = encontrar_aba(excel.sheet_names, ABA_COLABORADORES)
        aba_demitidos = encontrar_aba(
            excel.sheet_names, ABA_DEMITIDOS, ("demitid", "deslig")
        )

        if aba_colaboradores is None:
            resultado["erros"].append(
                f'A planilha não possui a aba "{ABA_COLABORADORES}".'
            )

        if aba_demitidos is None:
            resultado["erros"].append(
                f'A planilha não possui a aba "{ABA_DEMITIDOS}" '
                "(ou outra aba com \"demitidos\" ou \"desligados\" no nome)."
            )

        if resultado["erros"]:
            return resultado

        df_colaboradores = pd.read_excel(
            excel,
            sheet_name=aba_colaboradores,
            dtype=str,
        )

        df_demitidos = ler_aba_demitidos(excel, aba_demitidos)

        resultado["erros"].extend(
            validar_colunas(
                df_colaboradores,
                COLUNAS_COLABORADORES,
                aba_colaboradores,
            )
        )

        resultado["erros"].extend(
            validar_colunas(
                df_demitidos,
                COLUNAS_DEMITIDOS,
                aba_demitidos,
            )
        )

        if resultado["erros"]:
            return resultado

        resultado["erros"].extend(
            verificar_duplicidade_id_mat(
                df_colaboradores
            )
        )

        registros_colaboradores, erros_colaboradores = preparar_colaboradores(
            df_colaboradores,
            periodo_id,
        )

        resultado["erros"].extend(
            erros_colaboradores
        )

        resultado["erros"].extend(
            verificar_conflitos_banco(
                registros_colaboradores,
                periodo_id,
            )
        )

        if resultado["erros"]:
            return resultado

        registros_demitidos, avisos_demitidos = preparar_demitidos(
            df_demitidos,
            periodo_id,
        )
        resultado["avisos"].extend(avisos_demitidos)

        # Atualiza o cadastro permanente (nome/setor e crachás novos).
        try:
            resultado["cadastro_sincronizado"] = cadastro.sincronizar_da_planilha(
                registros_colaboradores,
                usuario=usuario,
            )
        except Exception as erro:
            resultado["avisos"].append(
                f"Cadastro permanente não foi atualizado: {erro}"
            )

        info = salvar_colaboradores(
            registros_colaboradores,
            periodo_id,
        )

        resultado["colaboradores"] = info["total"]
        resultado["retiradas_preservadas"] = info["retiradas_preservadas"]
        resultado["crachas_do_cadastro"] = info["crachas_do_cadastro"]
        resultado["avisos"].extend(info["crachas_duplicados_removidos"])

        info_demitidos = salvar_demitidos(
            registros_demitidos,
            periodo_id,
        )
        resultado["demitidos"] = info_demitidos["total"]
        resultado["demitidos_cesta_especial"] = sum(
            1 for r in registros_demitidos if r["cesta_especial"] > 0
        )
        resultado["retiradas_preservadas"] += info_demitidos["retiradas_preservadas"]

        return resultado

    except Exception as erro:
        resultado["erros"].append(
            f"Erro ao importar planilha: {erro}"
        )

        return resultado