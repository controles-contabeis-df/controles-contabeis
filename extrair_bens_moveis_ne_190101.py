"""
Bens Móveis (contas 1231101XX / 1231108XX / 1231118XX) — UG 190101 (SEODF) — exercício 2026.
Concilia SIGGO (contabilidade) x SISGEPAT (patrimônio) com foco nas Notas de Empenho (NE).
Somente leitura. Gera: Bens_Moveis_UG190101_SIGGO_x_SISGEPAT_2026.xlsx
"""
import os, sys, re
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from datetime import date
from pathlib import Path
import oracledb, pandas as pd
from dotenv import load_dotenv
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

PASTA = Path(__file__).parent
load_dotenv(PASTA / ".env")
UG, LO3, ANO = 190101, "021", 2026          # LO3 '021' = local de guarda da UG 190101 no SISGEPAT (de_para da conciliação)
HOJE = date.today()
SAIDA = PASTA / "Bens_Moveis_UG190101_SIGGO_x_SISGEPAT_2026.xlsx"
FAIXA = "({c} BETWEEN 123110100 AND 123110199 OR {c} BETWEEN 123110800 AND 123110899 OR {c} BETWEEN 123111800 AND 123111899)"
MESES = ["", "Janeiro","Fevereiro","Março","Abril","Maio","Junho","Julho","Agosto","Setembro","Outubro","Novembro","Dezembro"]
TIPO_DOC = {"NL": "NL – Nota de Lançamento", "NE": "NE – Nota de Empenho", "OB": "OB – Ordem Bancária"}

oracledb.init_oracle_client(lib_dir=r"C:\oracle\instantclient_23_0")
conn = oracledb.connect(user=os.environ["ORACLE_USER"], password=os.environ["ORACLE_PASS"], dsn=os.environ["ORACLE_DSN"])
def q(sql, **p):
    cur = conn.cursor(); cur.execute(sql, p)
    cols = [d[0] for d in cur.description]
    return pd.DataFrame(cur.fetchall(), columns=cols)

# ───────────────────────── SIGGO ─────────────────────────
ug_nome = q("SELECT TRIM(NOUG) N FROM MIL2026.VUNIDADEGESTORA WHERE COUG=:ug", ug=UG)["N"][0]

contas = q("""SELECT COCONTACONTABIL CONTA, TRIM(NOCONTACONTABIL) NOME FROM MIL2026.VCONTACONTABIL
              WHERE """ + FAIXA.format(c="COCONTACONTABIL"))

saldo = q("""SELECT s.COGESTAO GESTAO, s.COCONTACONTABIL CONTA,
        SUM(CASE WHEN s.INMES=0 THEN s.VADEBITO-s.VACREDITO ELSE 0 END) SALDO_INICIAL,
        SUM(CASE WHEN s.INMES>0 THEN s.VADEBITO ELSE 0 END) DEBITOS,
        SUM(CASE WHEN s.INMES>0 THEN s.VACREDITO ELSE 0 END) CREDITOS
      FROM MIL2026.VSALDOCONTABIL s
      WHERE s.COUG=:ug AND """ + FAIXA.format(c="s.COCONTACONTABIL") + """
      GROUP BY s.COGESTAO, s.COCONTACONTABIL""", ug=UG)
saldo = saldo.merge(contas, on="CONTA", how="left")
saldo["MOV"] = saldo["DEBITOS"] - saldo["CREDITOS"]
saldo["SALDO_ATUAL"] = saldo["SALDO_INICIAL"] + saldo["MOV"]
saldo["SUBITEM"] = saldo["CONTA"].astype(str).str[-2:]
saldo = saldo[(saldo[["SALDO_INICIAL","DEBITOS","CREDITOS"]].abs().sum(axis=1) > 0.005)].sort_values(["GESTAO","CONTA"])

lanc = q("""
SELECT l.COUG UG_EMITENTE, TRIM(ug.NOUG) NOME_UG_EMITENTE, l.COGESTAO GESTAO, l.NUDOCUMENTO DOC, l.NULANCAMENTO LINHA,
       l.COEVENTO EVENTO, ev.NOEVENTO NOME_EVENTO, l.COCONTACONTABIL CONTA, l.INDEBITOCREDITO DC, l.VALANCAMENTO VALOR,
       l.INMES MES, l.DALANCAMENTO DATA
FROM MIL2026.VLANCAMENTOCONTABIL l
LEFT JOIN MIL2026.VEVENTO ev ON ev.COEVENTO = l.COEVENTO
LEFT JOIN MIL2026.VUNIDADEGESTORA ug ON ug.COUG = l.COUG
WHERE l.COUGCONTAB=:ug AND """ + FAIXA.format(c="l.COCONTACONTABIL") + """
ORDER BY l.DALANCAMENTO, l.NUDOCUMENTO, l.NULANCAMENTO""", ug=UG)
# NE citada na conta corrente das demais linhas do MESMO documento (chave: Documento + UG emitente + Evento)
docs = sorted(set(lanc["DOC"]))
cc = q("SELECT COUG UG_EMITENTE, NUDOCUMENTO DOC, COEVENTO EVENTO, COCONTACORRENTE CC FROM MIL2026.VLANCAMENTOCONTABIL "
       "WHERE NUDOCUMENTO IN (" + ",".join(f"'{d}'" for d in docs) + ")")
cc["NE"] = cc["CC"].str.extract(r"^(\d{4}NE\d{5})")[0]
cc = cc.dropna(subset=["NE"]).drop_duplicates(["UG_EMITENTE","DOC","EVENTO","NE"])
cc = cc.groupby(["UG_EMITENTE","DOC","EVENTO"])["NE"].apply(lambda x: ";".join(sorted(x))).reset_index()
lanc = lanc.merge(cc, on=["UG_EMITENTE","DOC","EVENTO"], how="left")
lanc["NOME_UG_EMITENTE"] = lanc["NOME_UG_EMITENTE"].fillna("")
lanc = lanc.merge(contas, on="CONTA", how="left")
lanc["NOME_EVENTO"] = lanc["NOME_EVENTO"].fillna("").str.strip().str.capitalize()

nes = sorted({n for v in lanc["NE"].dropna() for n in v.split(";")})
ne_info = pd.DataFrame(columns=["NE","DATA_NE","CNPJ","CREDOR","VALOR_NE","PROCESSO","REFERENCIA"])
if nes:
    ins = ",".join(f"'{n}'" for n in nes)
    ne_info = q(f"""SELECT TRIM(n.NUNE) NE, n.DAEMISSAO DATA_NE, n.COCREDOR CNPJ, TRIM(cr.NOCREDOR) CREDOR,
                   n.VADOCUMENTO VALOR_NE, n.NUPROCESSO PROCESSO, TRIM(n.TXREFERENCIA) REFERENCIA
            FROM MIL2026.NOTAEMPENHO n LEFT JOIN MIL2026.CREDOR cr ON TRIM(cr.COCREDOR)=TRIM(n.COCREDOR)
            WHERE n.COUG=:ug AND n.NUNE IN ({ins})""", ug=UG)

# ───────────────────────── SISGEPAT ─────────────────────────
sis = q("""SELECT TRIM(bm.MO_TOMBAMENTO) TOMBAMENTO, bm.MO_DESCRICAO DESCRICAO, LPAD(bm.TP_CODIGO,2,'0') SUBITEM,
       bm.TP_DESCRICAO DESC_SUBITEM, bm.MO_DTAQUISICAO DT_AQUISICAO, bm.MO_DTINCORPORACAO DT_INCORPORACAO,
       bm.MO_VALORATUAL/100 VALOR, TRIM(bm.MO_NTEMPENHO) NE, bm.FO_CNPJ CNPJ, bm.MO_NMPROCESSO PROCESSO,
       bm.LO_DESCRICAO LOCAL, bm.UG_CODIGO UG_CADASTRO
FROM SIGGO.PAT_BENSMOVEIS bm
WHERE SUBSTR(bm.LO_CODIGO,1,3)=:lo AND bm.EL_CODIGO='52'
  AND bm.MO_DTINCORPORACAO IS NOT NULL AND bm.MO_DTAQUISICAO IS NOT NULL
  AND bm.MO_DTINCORPORACAO < :hoje AND bm.MO_DTAQUISICAO < :hoje""", lo=LO3, hoje=HOJE)
conn.close()
sis["INCORP_ANO"] = sis["DT_INCORPORACAO"] >= pd.Timestamp(ANO, 1, 1)
sis_ano = sis[sis["INCORP_ANO"]].sort_values(["DT_INCORPORACAO","TOMBAMENTO"])

_MIN = {"a","e","o","de","da","do","das","dos","em","no","na","para","por","com","sem","ou","ao"}
def tc(x):
    if not isinstance(x, str): return x
    ws = x.strip().lower().split()
    return " ".join(w if (i and w in _MIN) else w.capitalize() for i, w in enumerate(ws))

# ───────────────────────── Preparação das abas ─────────────────────────
nome_sub = contas.assign(SUBITEM=contas["CONTA"].astype(str).str[-2:]).groupby("SUBITEM")["NOME"].first()

# 1) Resumo por conta
resumo = pd.DataFrame({
    "Gestão": saldo["GESTAO"].astype(int).map(lambda g: f"{g:05d}"),
    "Conta contábil": saldo["CONTA"].astype(str),
    "Nome da conta": saldo["NOME"].map(tc),
    "Saldo em 01/01/2026": saldo["SALDO_INICIAL"],
    "Entradas no ano (débitos)": saldo["DEBITOS"],
    "Saídas no ano (créditos)": saldo["CREDITOS"],
    "Movimento do ano (entradas − saídas)": saldo["MOV"],
    f"Saldo em {HOJE:%d/%m/%Y}": saldo["SALDO_ATUAL"],
})

# 2) Movimento detalhado
m = lanc.copy()
m["Efeito"] = m.apply(lambda r: r["VALOR"] if r["DC"] == "D" else -r["VALOR"], axis=1)
m = m.merge(ne_info.drop_duplicates("NE").rename(columns={"NE": "NE1"}), left_on=m["NE"].str.split(";").str[0], right_on="NE1", how="left")
def tipo(d): return TIPO_DOC.get(d[4:6], d[4:6])
mov = pd.DataFrame({
    "Gestão": m["GESTAO"].astype(int).map(lambda g: f"{g:05d}"),
    "UG emitente do documento": m["UG_EMITENTE"].astype(str) + " – " + m["NOME_UG_EMITENTE"].map(tc),
    "Mês": m["MES"].map(lambda i: MESES[int(i)]),
    "Data do lançamento": pd.to_datetime(m["DATA"]),
    "Documento (Nº)": m["DOC"],
    "Tipo de documento": m["DOC"].map(tipo),
    "Nº da linha no documento": m["LINHA"],
    "Evento contábil": m["EVENTO"].astype(str) + " – " + m["NOME_EVENTO"],
    "Conta contábil": m["CONTA"].astype(str),
    "Nome da conta": m["NOME"].map(tc),
    "Débito ou Crédito": m["DC"].map({"D": "Débito (aumenta o saldo)", "C": "Crédito (diminui o saldo)"}),
    "Valor do lançamento": m["VALOR"],
    "Efeito no saldo da conta": m["Efeito"],
    "Nota de Empenho (NE) relacionada": m.apply(lambda r: r["NE"] if isinstance(r["NE"], str) else ("Sem NE (transferência recebida de outra UG)" if r["UG_EMITENTE"] != UG else "Sem NE (ajuste/reclassificação)"), axis=1),
    "Credor (CNPJ)": m["CNPJ"],
    "Credor (nome)": m["CREDOR"],
    "Processo SEI": m["PROCESSO"],
    "Referência da NE": m["REFERENCIA"],
})

# 3) Conciliação por NE
sg_ne = m.assign(NEK=m["NE"].fillna("(sem NE)")).groupby("NEK").agg(
    SIGGO_ENT=("VALOR", lambda s: s[m.loc[s.index, "DC"] == "D"].sum()),
    SIGGO_SAI=("VALOR", lambda s: s[m.loc[s.index, "DC"] == "C"].sum()),
    QTD_LANC=("DOC", "nunique")).reset_index().rename(columns={"NEK": "NE"})
sg_ne["SIGGO_LIQ"] = sg_ne["SIGGO_ENT"] - sg_ne["SIGGO_SAI"]
sp_ne = sis_ano.assign(NEK=sis_ano["NE"].fillna("(sem NE)")).groupby("NEK").agg(
    SISGEPAT=("VALOR", "sum"), QTD_BENS=("TOMBAMENTO", "count")).reset_index().rename(columns={"NEK": "NE"})
cn = sg_ne.merge(sp_ne, on="NE", how="outer").fillna({"SIGGO_ENT":0,"SIGGO_SAI":0,"SIGGO_LIQ":0,"SISGEPAT":0,"QTD_LANC":0,"QTD_BENS":0})
cn = cn.merge(ne_info.drop_duplicates("NE"), on="NE", how="left")
cn["DIF"] = (cn["SIGGO_LIQ"] - cn["SISGEPAT"]).round(2)
def situ(r):
    if r["NE"] == "(sem NE)": return "Sem NE (transferências recebidas e ajustes)" if r["SIGGO_LIQ"] or r["SIGGO_ENT"] else "Bens sem NE informada"
    if abs(r["DIF"]) < 0.01: return "Conciliado"
    if r["NE"][:4] != str(ANO) and r["SIGGO_LIQ"] == 0: return "NE de exercício anterior: bens incorporados em 2026; registro contábil provavelmente de 2025 (não consultado)"
    if r["SISGEPAT"] == 0: return "Só no SIGGO (sem bens incorporados no SISGEPAT em 2026)"
    if r["SIGGO_LIQ"] == 0: return "Só no SISGEPAT (sem lançamento líquido no SIGGO em 2026)"
    return "Divergente"
cn["SIT"] = cn.apply(situ, axis=1)
cn = cn.sort_values("NE")
conc_ne = pd.DataFrame({
    "Nota de Empenho (NE)": cn["NE"], "Credor": cn["CREDOR"], "Processo SEI": cn["PROCESSO"],
    "Valor empenhado (NE)": cn["VALOR_NE"],
    "SIGGO – Débitos no ano": cn["SIGGO_ENT"], "SIGGO – Créditos (estornos) no ano": cn["SIGGO_SAI"],
    "SIGGO – Valor líquido registrado": cn["SIGGO_LIQ"],
    "Nº de documentos no SIGGO": cn["QTD_LANC"].astype(int),
    "SISGEPAT – Valor dos bens incorporados em 2026": cn["SISGEPAT"], "SISGEPAT – Nº de bens": cn["QTD_BENS"].astype(int),
    "Diferença (SIGGO − SISGEPAT)": cn["DIF"], "Situação": cn["SIT"],
})

# 4) Conciliação por subitem
sg_sub = saldo.groupby("SUBITEM").agg(SI=("SALDO_INICIAL","sum"), MV=("MOV","sum"), SA=("SALDO_ATUAL","sum")).reset_index()
sp_sub = sis.groupby("SUBITEM").apply(lambda g: pd.Series({
    "SP_INI": g.loc[~g["INCORP_ANO"], "VALOR"].sum(), "SP_ANO": g.loc[g["INCORP_ANO"], "VALOR"].sum(),
    "SP_TOT": g["VALOR"].sum(), "DESC": g["DESC_SUBITEM"].iloc[0]}), include_groups=False).reset_index()
cs = sg_sub.merge(sp_sub, on="SUBITEM", how="outer").fillna({"SI":0,"MV":0,"SA":0,"SP_INI":0,"SP_ANO":0,"SP_TOT":0})
cs["NOME"] = cs["SUBITEM"].map(nome_sub).map(tc).fillna(cs["DESC"].map(tc))
cs["DIF"] = (cs["SA"] - cs["SP_TOT"]).round(2)
cs = cs[(cs[["SI","MV","SA","SP_TOT"]].abs().sum(axis=1) > 0.005)].sort_values("SUBITEM")
conc_sub = pd.DataFrame({
    "Subitem": cs["SUBITEM"], "Descrição do subitem": cs["NOME"],
    "SIGGO – Saldo em 01/01/2026": cs["SI"], "SIGGO – Movimento do ano": cs["MV"], f"SIGGO – Saldo em {HOJE:%d/%m/%Y}": cs["SA"],
    "SISGEPAT – Bens incorporados até 31/12/2025": cs["SP_INI"], "SISGEPAT – Bens incorporados em 2026": cs["SP_ANO"],
    f"SISGEPAT – Total em {HOJE:%d/%m/%Y}": cs["SP_TOT"], "Diferença final (SIGGO − SISGEPAT)": cs["DIF"],
})

# 5) Bens SISGEPAT incorporados em 2026
bens = pd.DataFrame({
    "Nº do tombamento": sis_ano["TOMBAMENTO"], "Descrição do bem": sis_ano["DESCRICAO"],
    "Subitem": sis_ano["SUBITEM"], "Descrição do subitem": sis_ano["DESC_SUBITEM"],
    "Data de aquisição": pd.to_datetime(sis_ano["DT_AQUISICAO"]), "Data de incorporação": pd.to_datetime(sis_ano["DT_INCORPORACAO"]),
    "Valor do bem": sis_ano["VALOR"], "Nota de Empenho (NE)": sis_ano["NE"], "CNPJ do fornecedor": sis_ano["CNPJ"],
    "Processo SEI": sis_ano["PROCESSO"], "Local de guarda": sis_ano["LOCAL"], "UG no cadastro do bem": sis_ano["UG_CADASTRO"],
})

# ───────────────────────── Escrita e formatação ─────────────────────────
AZUL, CINZA = "0D1B3E", "F2F5F9"
borda = Border(bottom=Side(style="thin", color="DCE3ED"))
def formatar(ws, df, titulo, subtitulo, moeda, datas=(), larg=None, total=None, wrap=()):
    ws.insert_rows(1, 3)
    ws["A1"] = titulo; ws["A1"].font = Font(bold=True, size=14, color=AZUL)
    ws["A2"] = subtitulo; ws["A2"].font = Font(italic=True, size=10, color="6B7A99")
    hdr = 4
    for i, col in enumerate(df.columns, 1):
        c = ws.cell(hdr, i); c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=AZUL)
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.row_dimensions[hdr].height = 48
    for r in range(hdr + 1, ws.max_row + 1):
        for i, col in enumerate(df.columns, 1):
            c = ws.cell(r, i); c.border = borda
            if col in moeda: c.number_format = '#,##0.00;[Red]-#,##0.00'
            if col in datas: c.number_format = "dd/mm/yyyy"
            if col in wrap: c.alignment = Alignment(wrap_text=True, vertical="top")
        if (r - hdr) % 2 == 0:
            for i in range(1, len(df.columns) + 1): ws.cell(r, i).fill = PatternFill("solid", fgColor=CINZA)
    if total:
        tr = ws.max_row + 1
        ws.cell(tr, 1, "TOTAL").font = Font(bold=True)
        for i, col in enumerate(df.columns, 1):
            if col in total:
                c = ws.cell(tr, i, float(df[col].sum())); c.number_format = '#,##0.00;[Red]-#,##0.00'; c.font = Font(bold=True)
        for i in range(1, len(df.columns) + 1):
            ws.cell(tr, i).fill = PatternFill("solid", fgColor="E8F0F8"); ws.cell(tr, i).border = Border(top=Side(style="medium", color="0090A8"))
    for i, col in enumerate(df.columns, 1):
        w = (larg or {}).get(col, 18 if col in moeda else 22)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(hdr + 1, 3)
    ws.auto_filter.ref = f"A{hdr}:{get_column_letter(len(df.columns))}{hdr + len(df)}"
    ws.sheet_view.showGridLines = False

M = lambda df: [c for c in df.columns if df[c].dtype.kind == "f" and c not in ("Nº de documentos no SIGGO",)]
cab = f"UG {UG} – {ug_nome.title()}  |  Exercício {ANO}  |  Posição em {HOJE:%d/%m/%Y}"

with pd.ExcelWriter(SAIDA, engine="openpyxl") as w:
    leia = pd.DataFrame({"Leia-me": [""]}); leia.to_excel(w, sheet_name="Leia-me", index=False)
    resumo.to_excel(w, sheet_name="1-Resumo por conta", index=False, startrow=0)
    mov.to_excel(w, sheet_name="2-Movimento SIGGO (lançamentos)", index=False)
    conc_ne.to_excel(w, sheet_name="3-Conciliação por NE", index=False)
    conc_sub.to_excel(w, sheet_name="4-Conciliação por subitem", index=False)
    bens.to_excel(w, sheet_name="5-Bens SISGEPAT 2026", index=False)
    wb = w.book
    formatar(wb["1-Resumo por conta"], resumo, "Bens móveis – saldo inicial, movimento do ano e saldo atual (SIGGO)", cab,
             M(resumo), larg={"Nome da conta": 48, "Gestão": 10, "Conta contábil": 16}, total=M(resumo))
    formatar(wb["2-Movimento SIGGO (lançamentos)"], mov, "Movimento do ano – lançamentos contábeis nas contas de bens móveis (SIGGO)", cab,
             ["Valor do lançamento", "Efeito no saldo da conta"], datas=("Data do lançamento",),
             larg={"UG emitente do documento": 44, "Evento contábil": 42, "Nome da conta": 40, "Débito ou Crédito": 26, "Nota de Empenho (NE) relacionada": 34,
                   "Credor (nome)": 38, "Processo SEI": 26, "Referência da NE": 24, "Documento (Nº)": 16, "Tipo de documento": 24,
                   "Gestão": 10, "Mês": 12, "Data do lançamento": 14, "Nº da linha no documento": 12, "Conta contábil": 14, "Credor (CNPJ)": 18})
    formatar(wb["3-Conciliação por NE"], conc_ne, "Conciliação por Nota de Empenho: SIGGO × SISGEPAT (movimento de 2026)", cab,
             M(conc_ne), larg={"Credor": 38, "Processo SEI": 26, "Situação": 70, "Nota de Empenho (NE)": 22},
             total=[c for c in M(conc_ne) if c != "Valor empenhado (NE)"] )
    formatar(wb["4-Conciliação por subitem"], conc_sub, "Conciliação por subitem de bens móveis: SIGGO × SISGEPAT", cab,
             M(conc_sub), larg={"Descrição do subitem": 46, "Subitem": 9}, total=M(conc_sub))
    formatar(wb["5-Bens SISGEPAT 2026"], bens, "Bens incorporados ao patrimônio em 2026 (SISGEPAT)", cab,
             ["Valor do bem"], datas=("Data de aquisição", "Data de incorporação"),
             larg={"Descrição do bem": 70, "Descrição do subitem": 38, "Local de guarda": 44, "Processo SEI": 24, "Nº do tombamento": 16, "Subitem": 9,
                   "CNPJ do fornecedor": 18, "Nota de Empenho (NE)": 18, "Valor do bem": 16}, total=["Valor do bem"])

    ws = wb["Leia-me"]; ws.sheet_view.showGridLines = False; ws.column_dimensions["A"].width = 120
    linhas = [
        ("Bens móveis – UG 190101 (Secretaria de Obras e Infraestrutura do DF) – exercício 2026", "t"),
        (f"Posição em {HOJE:%d/%m/%Y}. Planilha de consulta: nenhum dado foi alterado nos sistemas.", ""),
        ("", ""),
        ("DE ONDE VÊM OS DADOS", "h"),
        ("• SIGGO (contabilidade): saldos e lançamentos das contas 1231101XX (Bens Móveis), 1231108XX (Bens Móveis em Almoxarifado) e 1231118XX (Bens Móveis – Importações).", ""),
        ("• SISGEPAT (patrimônio): cadastro dos bens (tombamento), elemento de despesa 52 – Equipamentos e Material Permanente, local de guarda da Secretaria.", ""),
        ("• A ligação entre os dois é feita pelo SUBITEM (últimos 2 dígitos da conta contábil = tipo do bem no SISGEPAT) e pelo número da Nota de Empenho (NE), que o SISGEPAT registra em cada bem.", ""),
        ("", ""),
        ("O QUE HÁ EM CADA ABA", "h"),
        ("1-Resumo por conta (SIGGO): por conta contábil, o saldo em 01/01/2026, as entradas (débitos) e saídas (créditos) do ano e o saldo atual.", ""),
        ("2-Movimento SIGGO: cada lançamento do ano nessas contas, com documento, evento, valor, efeito no saldo e a NE relacionada (com credor e processo).", ""),
        ("3-Conciliação por NE: para cada NE, o valor líquido registrado no SIGGO versus o valor dos bens incorporados no SISGEPAT em 2026. Mostra onde há registro nos dois, em só um ou divergência.", ""),
        ("4-Conciliação por subitem: saldo inicial, movimento e saldo atual do SIGGO versus o total do SISGEPAT, por tipo de bem.", ""),
        ("5-Bens SISGEPAT 2026: relação dos bens incorporados ao patrimônio em 2026, com a NE de cada um.", ""),
        ("", ""),
        ("COMO LER", "h"),
        ("• Débito = entrada, aumenta o saldo do bem. Crédito = saída ou estorno, diminui o saldo.", ""),
        ("• NL (Nota de Lançamento) é o documento contábil em que o bem é registrado; a NE (empenho) aparece nas demais linhas do mesmo documento.", ""),
        ("• Diferença = SIGGO − SISGEPAT. Valor zero significa conciliado; positivo, o SIGGO registra mais; negativo, o SISGEPAT registra mais.", ""),
        ("", ""),
        ("CUIDADOS NA INTERPRETAÇÃO", "h"),
        ("• O saldo inicial do SIGGO vem de exercícios anteriores e não tem NE neste ano. No SISGEPAT, o 'saldo inicial' é aproximado: soma dos bens incorporados até 31/12/2025 pelo valor atual do cadastro (bens baixados/transferidos depois não aparecem).", ""),
        ("• Alguns lançamentos foram emitidos por outras UGs e contabilizados na 190101 (transferências de bens recebidas; coluna 'UG emitente'). Não têm NE.", ""),
        ("• Lançamentos sem NE (ajustes e reclassificações entre contas) aparecem como 'Sem NE'. Algumas NEs são de exercícios anteriores (ex.: 2025NE...), e seus dados de credor não foram consultados.", ""),
        ("• Lançamentos de uma NE podem ter estorno (crédito) e novo registro (débito); por isso a conciliação por NE usa o valor líquido.", ""),
        ("• A conta 123111791 (Parque de Iluminação Pública) não é considerada bem móvel nesta análise, conforme a conciliação já existente.", ""),
    ]
    for i, (t, k) in enumerate(linhas, 1):
        c = ws.cell(i, 1, t); c.alignment = Alignment(wrap_text=True, vertical="top")
        if k == "t": c.font = Font(bold=True, size=15, color=AZUL)
        elif k == "h": c.font = Font(bold=True, size=11, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=AZUL)
    ws.cell(1, 1).value = linhas[0][0]
    wb.active = 0

chk = abs(resumo.iloc[:,6].sum() - mov["Efeito no saldo da conta"].sum())
print("Conferência movimento (resumo x lançamentos):", round(chk,2)); print()
print(conc_ne.drop(columns=["Credor","Processo SEI"]).to_string(index=False)); print()
print(conc_sub.to_string(index=False)); print("\nBens SISGEPAT 2026:", len(bens), "| total", round(bens["Valor do bem"].sum(), 2))
print("Arquivo:", SAIDA)
