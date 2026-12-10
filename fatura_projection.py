"""Calculos puros para estimar a fatura corrente sem misturar datas de compra."""

import re
import pandas as pd
from datetime import date, timedelta


def parse_parcela(valor):
    """Converte '3/10' em (3, 10); compras a vista/invalidas retornam None."""
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(valor or ""))
    if not m:
        return None
    atual, total = int(m.group(1)), int(m.group(2))
    return (atual, total) if 1 <= atual <= total else None


MAX_PARCELAS = 24


def valores_parcelas(total, n):
    """(1ª parcela, demais) de ``total`` em ``n`` vezes; o centavo que sobra fica na 1ª, como no cartão."""
    n = max(int(n or 1), 1)
    centavos = round(float(total) * 100)
    demais = int(centavos / n)                    # trunca em direção a zero (vale para estorno também)
    return (centavos - demais * (n - 1)) / 100, demais / 100


def parcelar(linha, n):
    """Lançamento à mão no crédito parcelado em ``n`` vezes: a linha passa a valer a 1ª parcela e guarda
    ``parcela`` ("1/n") e ``data_compra`` (dd/mm/aaaa), como a linha da fatura importada. As parcelas
    seguintes entram pela projeção (``projetar_parcelas``) até a fatura do banco chegar."""
    n = int(n or 1)
    if n <= 1:
        return linha
    if n > MAX_PARCELAS:
        raise ValueError(f"No máximo {MAX_PARCELAS} parcelas.")
    primeira, _ = valores_parcelas(linha["valor"], n)
    return {**linha, "valor": primeira, "parcela": f"1/{n}",
            "data_compra": pd.Timestamp(linha["data"]).strftime("%d/%m/%Y")}


def meses_entre(origem, destino):
    return (destino.year - origem.year) * 12 + destino.month - origem.month


def projetar_parcelas(df, ano, mes, cartao, fechamentos=None, fonte_semanal="Semanal"):
    """Projeta parcelas de faturas anteriores ainda devidas no mes-alvo.

    Cada linha representa a parcela cobrada no mes salvo em ``data``. Para um
    registro 3/10 de agosto, por exemplo, setembro recebe a 4/10 pelo mesmo valor.
    Compras parceladas lançadas à mão (``parcela`` "1/n") entram também, no mês da fatura
    delas (``despesas_da_analise``), até a fatura do banco chegar — depois vale a linha do banco.
    """
    vazio = {"total": 0.0, "itens": pd.DataFrame(), "com_parcela": 0, "candidatos": 0}
    if df.empty:
        return vazio

    d = df.copy()
    fonte = d.get("fonte", pd.Series("", index=d.index)).astype(str)
    banco = d.get("banco", pd.Series("", index=d.index)).astype(str).str.strip().str.casefold()
    d = d[(fonte == "C6 Bank") & (banco == str(cartao).strip().casefold())].copy()
    if "parcela" in df.columns:
        analise = despesas_da_analise(df, fechamentos, fonte_semanal)
        manuais = analise[analise["fonte"].astype(str).eq(fonte_semanal)
                          & mascara_credito_cartao(analise, cartao)
                          & analise["parcela"].apply(parse_parcela).notna()]
        d = pd.concat([d, manuais], ignore_index=True)
    if d.empty:
        return vazio

    d["_data"] = pd.to_datetime(d.get("data"), errors="coerce")
    d["_valor"] = pd.to_numeric(d.get("valor"), errors="coerce").fillna(0)
    alvo = pd.Timestamp(year=int(ano), month=int(mes), day=1)
    d = d[d["_data"].notna() & (d["_data"] < alvo)].copy()
    candidatos = len(d)

    # O importador grava parcela_atual/parcelas_total; o lançamento à mão só tem o texto "1/n".
    parcela = d.get("parcela", pd.Series("", index=d.index)).apply(parse_parcela)
    for destino, coluna, i in (("_pa", "parcela_atual", 0), ("_pt", "parcelas_total", 1)):
        do_texto = pd.to_numeric(parcela.apply(lambda x, i=i: x[i] if x else None), errors="coerce")
        da_coluna = pd.to_numeric(d.get(coluna, pd.Series(None, index=d.index, dtype=object)), errors="coerce")
        d[destino] = da_coluna.fillna(do_texto)

    com_parcela = int(d["_pa"].notna().sum())
    # A mesma compra parcelada aparece em diversas faturas (3/10, 4/10, ...).
    # Para projetar, use somente a ocorrencia mais recente de cada compra; somar
    # todas as ocorrencias inflaria a fatura.
    data_compra = d.get("data_compra", pd.Series("", index=d.index)).astype(str).str.strip()
    if not data_compra.ne("").any():
        obs = d.get("observacao", pd.Series("", index=d.index)).astype(str)
        data_compra = obs.str.extract(r"Compra em\s+(.+)$", expand=False).fillna("")
    # A chave não usa o valor: o cartão põe o centavo que sobra na 1ª parcela (125,00 e depois
    # 124,99), e o valor diferente fazia a mesma compra ser projetada duas vezes. Usa o mês em que
    # a compra começou a ser cobrada (mês da fatura − parcela atual + 1).
    origem = d.apply(lambda r: (r["_data"] - pd.DateOffset(months=int(r["_pa"]) - 1)).strftime("%Y-%m")
                     if pd.notna(r["_pa"]) and pd.notna(r["_data"]) else "", axis=1)
    d["_chave_compra"] = (
        d.get("descricao", pd.Series("", index=d.index)).astype(str).str.strip().str.casefold()
        + "|" + data_compra
        + "|" + d["_pt"].astype(str)
        + "|" + origem
    )
    # vale a ocorrência mais recente de cada compra (a parcela mais nova, já sem o centavo da 1ª);
    # duas compras iguais na mesma fatura (mesma loja, dia e nº de parcelas) continuam as duas
    d = d[d["_data"] == d.groupby("_chave_compra")["_data"].transform("max")].copy()
    d["_offset"] = d["_data"].apply(lambda x: meses_entre(x, alvo))
    d["parcela_projetada"] = d["_pa"] + d["_offset"]
    itens = d[(d["_offset"] > 0) & (d["parcela_projetada"] <= d["_pt"])].copy()
    return {
        "total": float(itens["_valor"].sum()),
        "itens": itens,
        "com_parcela": com_parcela,
        "candidatos": candidatos,
    }


def semana_do_mes(datas):
    """Semana 1= dias 1-7, Semana 2=8-14, ... Semana 5=29-fim."""
    dt = pd.to_datetime(datas, errors="coerce")
    return ((dt.dt.day - 1) // 7 + 1).astype("Int64")


def inicio_semana(valor):
    d = pd.Timestamp(valor).date()
    return d - timedelta(days=d.weekday())


def competencia_fatura(valor, dia_fechamento=4):
    """Retorna (ano, mes) da fatura: compras apos o fechamento vao ao mes seguinte."""
    d = pd.Timestamp(valor).date()
    if d.day <= dia_fechamento:
        return d.year, d.month
    prox = pd.Timestamp(d) + pd.offsets.MonthBegin(1)
    return int(prox.year), int(prox.month)


def intervalo_fatura(ano, mes, dia_fechamento=4, dia_fechamento_anterior=None):
    fim = date(int(ano), int(mes), dia_fechamento)
    mes_anterior = pd.Timestamp(year=int(ano), month=int(mes), day=1) - pd.DateOffset(months=1)
    fechamento_anterior = dia_fechamento if dia_fechamento_anterior is None else int(dia_fechamento_anterior)
    inicio = date(int(mes_anterior.year), int(mes_anterior.month), fechamento_anterior + 1)
    return inicio, fim


def semana_no_ciclo_fatura(datas, ano, mes, dia_fechamento=4, dia_fechamento_anterior=None):
    """Numera blocos de 7 dias dentro do ciclo, começando no dia 5."""
    inicio, fim = intervalo_fatura(ano, mes, dia_fechamento, dia_fechamento_anterior)
    dt = pd.to_datetime(datas, errors="coerce")
    dias = (dt - pd.Timestamp(inicio)).dt.days
    semanas = (dias // 7 + 1).astype("Int64")
    return semanas.where((dt.dt.date >= inicio) & (dt.dt.date <= fim))


def faturas_encerradas(df_fechamentos, cartao):
    """{(ano, mes) da fatura encerrada: último dia que entrou nela}.

    O registro (ano, mes, dia) de ``fechamentos_fatura`` diz que a fatura do mês
    anterior fechou naquele dia (o ciclo (ano, mes) começa no dia seguinte).
    ``encerrada_em`` (ISO) é gravado pelo botão de encerrar; registros antigos só
    têm ``dia`` e valem como encerramento no mês anterior.
    """
    if df_fechamentos is None or df_fechamentos.empty:
        return {}
    d = df_fechamentos[
        df_fechamentos["cartao"].astype(str).str.strip().str.casefold().eq(str(cartao).strip().casefold())
    ]
    encerradas = {}
    for _, r in d.iterrows():
        ano, mes = pd.to_numeric(r.get("ano"), errors="coerce"), pd.to_numeric(r.get("mes"), errors="coerce")
        if pd.isna(ano) or pd.isna(mes):
            continue
        anterior = pd.Timestamp(year=int(ano), month=int(mes), day=1) - pd.DateOffset(months=1)
        enc = pd.to_datetime(str(r.get("encerrada_em", "")).strip(), format="%Y-%m-%d", errors="coerce")
        if pd.isna(enc):
            dia = pd.to_numeric(r.get("dia"), errors="coerce")
            if pd.isna(dia):
                continue
            try:
                enc = pd.Timestamp(year=int(anterior.year), month=int(anterior.month), day=int(dia))
            except ValueError:
                continue
        encerradas[(int(anterior.year), int(anterior.month))] = enc.date()
    return encerradas


def inicio_ciclo_aberto(encerradas):
    """Primeiro dia após o último encerramento; ``None`` se nunca encerrou."""
    return max(encerradas.values()) + timedelta(days=1) if encerradas else None


def lancamentos_semanais_fatura(df, cartao, inicio, fim, fonte="Semanal"):
    """Gastos lançados à mão no crédito do cartão dentro de [inicio, fim].

    Mesmo formato de ``semanas_fatura_importada``: serve para mostrar uma fatura
    já encerrada enquanto o arquivo dela ainda não foi importado.
    """
    if df is None or df.empty or "data" not in df.columns:
        return {"semanas": pd.DataFrame(), "fora": pd.DataFrame(), "total": 0.0}
    d = df[df.get("fonte", pd.Series("", index=df.index)).astype(str).eq(fonte)
           & mascara_credito_cartao(df, cartao)].copy()
    d["_compra"] = pd.to_datetime(d["data"], errors="coerce").dt.date
    d = d[d["_compra"].apply(lambda x: pd.notna(x) and inicio <= x <= fim)].copy()
    d["_valor"] = pd.to_numeric(d.get("valor"), errors="coerce").fillna(0)
    d["_inicio_semana"] = d["_compra"].apply(inicio_semana)
    return {"semanas": d.sort_values("_compra"), "fora": pd.DataFrame(), "total": float(d["_valor"].sum())}


def fatura_aberta(encerradas, hoje, dia_fechamento=4):
    """Fatura em andamento: a seguinte à última encerrada pelo usuário.

    Sem nenhum encerramento manual, cai na regra automática do dia de fechamento.
    """
    if not encerradas:
        return competencia_fatura(hoje, dia_fechamento)
    ano, mes = max(encerradas)
    prox = pd.Timestamp(year=ano, month=mes, day=1) + pd.DateOffset(months=1)
    return int(prox.year), int(prox.month)


def janela_semana(seg, dom, referencia, datas_encerramento):
    """Recorta a semana seg–dom no encerramento da fatura.

    O dia do encerramento pertence ao ciclo antigo; o seguinte já começa zerado.
    Retorna (inicio, fim) do trecho da semana que contém ``referencia``.
    """
    inicio, fim = seg, dom
    for enc in datas_encerramento:
        if not (seg <= enc < dom):
            continue
        if referencia > enc:
            inicio = max(inicio, enc + timedelta(days=1))
        else:
            fim = min(fim, enc)
    return inicio, fim


def data_compra_fatura(df):
    """Data real da compra de linhas importadas da fatura (dd/mm/aaaa).

    Importações novas gravam ``data_compra``; as antigas só têm "Compra em ..."
    na observação.
    """
    dc = df.get("data_compra", pd.Series("", index=df.index)).astype(str).str.strip()
    dc = dc.where(~dc.isin(["", "nan", "None"]), "")
    obs = df.get("observacao", pd.Series("", index=df.index)).astype(str)
    dc = dc.where(dc.ne(""), obs.str.extract(r"Compra em\s+(\S+)", expand=False).fillna(""))
    br = pd.to_datetime(dc, format="%d/%m/%Y", errors="coerce")
    iso = pd.to_datetime(dc, format="%Y-%m-%d", errors="coerce")
    return br.fillna(iso)


def meses_fatura_importados(df, cartao):
    """[(ano, mes)] das faturas do cartão importadas do C6, mais recente primeiro."""
    d = _linhas_fatura_importada(df, cartao)
    if d.empty:
        return []
    meses = pd.to_datetime(d["data"], errors="coerce").dropna()
    return sorted({(int(x.year), int(x.month)) for x in meses}, reverse=True)


def _linhas_fatura_importada(df, cartao):
    if df is None or df.empty or "data" not in df.columns:
        return pd.DataFrame()
    fonte = df.get("fonte", pd.Series("", index=df.index)).astype(str)
    banco = df.get("banco", pd.Series("", index=df.index)).astype(str).str.strip().str.casefold()
    return df[(fonte == "C6 Bank") & banco.eq(str(cartao).strip().casefold())]


def ciclo_fatura_importada(df, ano, mes, cartao):
    """(inicio, fim) reais do ciclo, lidos das próprias faturas importadas.

    O fechamento do C6 varia (dia 28 a 2), então o fim é a última compra da
    fatura e o início é o dia seguinte à última compra da fatura anterior.
    Sem a anterior importada, assume um mês antes do fim. ``None`` se não há
    datas de compra.
    """
    d = _linhas_fatura_importada(df, cartao)
    if d.empty:
        return None
    mes_fat = pd.to_datetime(d["data"], errors="coerce").dt.to_period("M")
    compra = data_compra_fatura(d)
    alvo = pd.Period(year=int(ano), month=int(mes), freq="M")
    fim = compra[mes_fat == alvo].max()
    if pd.isna(fim):
        return None
    fim_anterior = compra[mes_fat == alvo - 1].max()
    if pd.isna(fim_anterior):
        fim_anterior = fim - pd.DateOffset(months=1)
    return (fim_anterior + pd.Timedelta(days=1)).date(), fim.date()


def semanas_fatura_importada(df, ano, mes, cartao, inicio, fim):
    """Separa a fatura importada (ano, mes) em semanas pela data da compra.

    Compras dentro do ciclo [inicio, fim] ganham ``_inicio_semana`` (segunda);
    as demais (parcelas de compras antigas, compras lançadas com atraso) vão
    para ``fora``. ``semanas`` + ``fora`` somam a fatura inteira.
    """
    d = _linhas_fatura_importada(df, cartao).copy()
    if not d.empty:
        dt = pd.to_datetime(d["data"], errors="coerce")
        d = d[(dt.dt.year == int(ano)) & (dt.dt.month == int(mes))].copy()
    if d.empty:
        return {"semanas": pd.DataFrame(), "fora": pd.DataFrame(), "total": 0.0}
    d["_valor"] = pd.to_numeric(d.get("valor"), errors="coerce").fillna(0)
    d["_compra"] = data_compra_fatura(d).dt.date
    no_ciclo = d["_compra"].apply(lambda x: pd.notna(x) and inicio <= x <= fim)
    semanas = d[no_ciclo].copy()
    semanas["_inicio_semana"] = semanas["_compra"].apply(inicio_semana)
    return {
        "semanas": semanas.sort_values("_compra"),
        "fora": d[~no_ciclo].sort_values("_compra", na_position="first"),
        "total": float(d["_valor"].sum()),
    }


def mascara_credito_cartao(df, cartao, cartao_legado="C6 BRU"):
    """Seleciona compras no credito do cartao.

    Antes de o campo ``banco`` existir nos gastos semanais, as compras no
    credito eram salvas em branco. Apenas nesse legado, branco pertence ao
    cartao padrao C6 BRU; novos registros sempre gravam o cartao explicitamente.
    """
    fp = df.get("forma_pagamento", pd.Series("", index=df.index)).astype(str).str.casefold()
    banco = df.get("banco", pd.Series("", index=df.index)).astype(str).str.strip().str.casefold()
    alvo = str(cartao).strip().casefold()
    eh_credito = fp.str.contains("crédito|credito", regex=True, na=False)
    eh_cartao = banco.eq(alvo)
    if alvo == str(cartao_legado).strip().casefold():
        eh_cartao = eh_cartao | banco.eq("")
    return eh_credito & eh_cartao


def aplicar_edicoes_semanais(df_completo, editado):
    """Aplica edição/exclusão de uma tabela semanal usando o ID estável."""
    full = df_completo.copy()
    ids_excluir = set(
        editado.loc[editado.get("Excluir", False) == True, "id"].astype(str)
    ) if "Excluir" in editado.columns else set()
    campos = ["data", "descricao", "categoria", "valor", "forma_pagamento", "banco"]
    for _, row in editado.iterrows():
        rid = str(row.get("id", ""))
        if not rid or rid in ids_excluir:
            continue
        mask = full["id"].astype(str).eq(rid)
        if not mask.any():
            continue
        for campo in campos:
            if campo not in row.index:
                continue
            valor = row[campo]
            if campo == "data":
                valor = pd.Timestamp(valor).strftime("%Y-%m-%d") if pd.notna(valor) else ""
            elif campo == "valor":
                valor = round(float(valor), 2)
            else:
                valor = str(valor)
            full.loc[mask, campo] = valor
        if "forma_pagamento" in row.index and "crédito" not in str(row["forma_pagamento"]).casefold():
            full.loc[mask, "banco"] = ""
    if ids_excluir:
        full = full[~full["id"].astype(str).isin(ids_excluir)].copy()
    return full, len(ids_excluir)


def resumo_categorias(df):
    """Gastos da semana por categoria, do maior para o menor: categoria, valor, pct (do total), lancamentos."""
    if df.empty or "valor" not in df.columns:
        return pd.DataFrame(columns=["categoria", "valor", "pct", "lancamentos"])
    base = df.assign(
        categoria=df.get("categoria", pd.Series("", index=df.index)).fillna("").astype(str).str.strip()
                    .replace("", "Sem categoria"),
        valor=pd.to_numeric(df["valor"], errors="coerce").fillna(0.0),
    )
    resumo = (base.groupby("categoria")["valor"].agg(valor="sum", lancamentos="count").reset_index()
              .sort_values(["valor", "categoria"], ascending=[False, True]).reset_index(drop=True))
    resumo["valor"] = resumo["valor"].round(2)
    total = float(resumo["valor"].sum())
    resumo["pct"] = (resumo["valor"] / total * 100).round(1) if total else 0.0
    return resumo[["categoria", "valor", "pct", "lancamentos"]]


def despesas_da_analise(df, fechamentos=None, fonte_semanal="Semanal"):
    """Despesas que entram no dashboard e nas análises.

    Lançado à mão (fonte Semanal, pelo app ou pela página da semana) entra sempre, menos o crédito
    de um cartão cuja fatura é importada: essa compra conta só até a fatura dela chegar. Depois da
    importação vale a linha do banco — compras até a última compra da fatura importada mais recente
    saem, para não contar duas vezes. As que ficam vão para o mês da fatura delas (dia 1, como a
    fatura importada), para o mês não somar duas faturas: a fatura é a primeira encerrada depois da
    compra (``fechamentos``) ou, sem encerramento, a seguinte à última importada/encerrada.
    """
    if df is None or df.empty or "fonte" not in df.columns:
        return df
    df = df.copy()
    fonte = df["fonte"].astype(str)
    semanal = fonte.eq(fonte_semanal)
    trocadas = pd.Series(False, index=df.index)
    compra = pd.to_datetime(df.get("data"), errors="coerce").dt.date
    banco = df.get("banco", pd.Series("", index=df.index)).astype(str).str.strip()
    for cartao in sorted(set(banco[fonte.eq("C6 Bank")]) - {""}):
        importados = meses_fatura_importados(df, cartao)
        ultimo_fim = None
        for ano, mes in importados:
            ciclo = ciclo_fatura_importada(df, ano, mes, cartao)
            if ciclo is not None and (ultimo_fim is None or ciclo[1] > ultimo_fim):
                ultimo_fim = ciclo[1]
        if ultimo_fim is None:
            continue
        credito = semanal & mascara_credito_cartao(df, cartao)
        ate_fim = compra.apply(lambda x: pd.notna(x) and x <= ultimo_fim)
        trocadas |= credito & ate_fim

        encerradas = faturas_encerradas(fechamentos, cartao)
        ultima = max(list(encerradas) + importados)
        aberta = pd.Timestamp(year=ultima[0], month=ultima[1], day=1) + pd.DateOffset(months=1)

        def _mes_fatura(x):
            depois = [(fim, am) for am, fim in encerradas.items() if am > importados[0] and fim >= x]
            ano, mes = min(depois)[1] if depois else (aberta.year, aberta.month)
            return f"{int(ano):04d}-{int(mes):02d}-01"

        mover = credito & ~ate_fim & compra.notna()
        df.loc[mover, "data"] = compra[mover].apply(_mes_fatura)
        if "data_dt" in df.columns:
            df.loc[mover, "data_dt"] = pd.to_datetime(df.loc[mover, "data"])
    return df[~trocadas].copy()
