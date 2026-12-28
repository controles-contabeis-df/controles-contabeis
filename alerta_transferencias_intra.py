"""
Monitoramento de Transferências Intragovernamentais — 35XX2XXXX × 45XX2XXXX

Alerta por documento (e não pelo saldo global), quando, ao mesmo tempo:
  1. não fecha nas contas de transferência intra (35XX2XXXX × 45XX2XXXX);
  2. não fecha no intra completo de VPD × VPA (3XXX2XXXX × 4XXX2XXXX);
  3. não é anulado por outro documento (pares ou trios de valores opostos).

Considera lançamentos datados a partir de INICIO_MONITORAMENTO (inclusive).
Sem documentos nessas condições, nenhum e-mail é enviado.

Uso:
    python alerta_transferencias_intra.py
    python alerta_transferencias_intra.py --dry-run
"""
import argparse, base64, os
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import oracledb
from dotenv import load_dotenv

PASTA = Path(__file__).parent
load_dotenv(PASTA / ".env")

ORACLE_USER = os.environ["ORACLE_USER"]
ORACLE_PASS = os.environ["ORACLE_PASS"]
ORACLE_DSN  = os.environ["ORACLE_DSN"]

INSTANT_CLIENT_DIR = r"C:\oracle\instantclient_23_0"
TOKEN  = PASTA / "gmail_token.json"
SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

REMETENTE     = os.environ["EMAIL_REMETENTE"]
DESTINATARIOS = [d.strip() for d in os.environ["DESTINATARIOS_INTRA"].split(",") if d.strip()]

# Data a partir da qual o monitoramento é válido (lançamentos anteriores são ignorados)
INICIO_MONITORAMENTO = date(2026, 8, 14)

MESES = {1:"Janeiro",2:"Fevereiro",3:"Março",4:"Abril",5:"Maio",6:"Junho",
         7:"Julho",8:"Agosto",9:"Setembro",10:"Outubro",11:"Novembro",12:"Dezembro"}

MAX_DOCS_EMAIL = 50


# ─── Consulta por documento ──────────────────────────────────────────────────
# DIV      = D − C nas contas de transferência intra (35XX2 e 45XX2)
# HAVING   = exige divergência nas transferências E no intra completo (3XXX2 × 4XXX2)
SQL_DOCS = """
WITH base AS (
  SELECT
    COGESTAO,
    COUG,
    TRIM(NUDOCUMENTO) AS NUDOCUMENTO,
    DALANCAMENTO,
    CASE WHEN INDEBITOCREDITO='D' THEN  VALANCAMENTO
         WHEN INDEBITOCREDITO='C' THEN -VALANCAMENTO
         ELSE 0 END AS VALOR,
    CASE WHEN SUBSTR(TO_CHAR(COCONTACONTABIL),1,2) IN ('35','45')
         THEN 1 ELSE 0 END AS TRANSF
  FROM MIL2026.VLANCAMENTOCONTABIL
  WHERE DALANCAMENTO >= :inicio
    AND SUBSTR(TO_CHAR(COCONTACONTABIL),1,1) IN ('3','4')
    AND SUBSTR(TO_CHAR(COCONTACONTABIL),5,1) = '2'
),
doc_div AS (
  SELECT
    COGESTAO,
    COUG,
    NUDOCUMENTO,
    ROUND(SUM(VALOR * TRANSF), 2) AS DIV,
    TO_CHAR(MIN(DALANCAMENTO), 'DD/MM/YYYY') AS DATA
  FROM base
  GROUP BY COGESTAO, COUG, NUDOCUMENTO
  HAVING ABS(ROUND(SUM(VALOR * TRANSF), 2)) > 0.005
     AND ABS(ROUND(SUM(VALOR), 2)) > 0.005
)
SELECT
  d.COGESTAO,
  d.COUG,
  ge.NOGESTAO,
  ue.NOUG,
  d.NUDOCUMENTO,
  d.DATA,
  d.DIV
FROM doc_div d
LEFT JOIN MIL2026.VUNIDADEGESTORA ue ON ue.COUG     = d.COUG
LEFT JOIN MIL2026.GESTAO          ge ON ge.COGESTAO = d.COGESTAO
ORDER BY ABS(d.DIV) DESC, d.COUG, d.NUDOCUMENTO
"""


# ─── Formatação ───────────────────────────────────────────────────────────────
def brl(v):
    if v is None:
        return "—"
    v = round(v, 2)
    if v == 0:
        return "R$ 0,00"
    sinal = "-" if v < 0 else ""
    return f"{sinal}R$ {abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def fmt_gestao(v):
    try:
        return str(int(v)).zfill(6)
    except Exception:
        return str(v)

def cor_valor(v):
    if v is None or round(v, 2) == 0:
        return "#6b7a99"
    return "#c0392b" if v < 0 else "#1a7a44"


# ─── Filtragem: mantém apenas documentos que efetivamente abrem a equação ────
# Documentos estornados (contrabalanceados por outros de valor oposto) são
# removidos em três passagens: pares exatos (v, -v), grupos de três e grupos de
# quatro lançados na mesma data.
def filtrar_contribuintes(docs, tolerancia=0.005):
    from collections import defaultdict

    itens = [(round(float(d["DIV"]), 2), i) for i, d in enumerate(docs)]
    cancelados = set()

    # Passagem 1 — pares exatos (v e -v)
    pos_map = defaultdict(list)
    neg_map = defaultdict(list)
    for v, i in itens:
        (pos_map if v > 0 else neg_map)[v].append(i)

    for v, pos_idxs in pos_map.items():
        neg_idxs = neg_map.get(-v, [])
        for k in range(min(len(pos_idxs), len(neg_idxs))):
            cancelados.add(pos_idxs[k])
            cancelados.add(neg_idxs[k])

    # Passagem 2 — trios que somam zero entre os remanescentes
    rem = [(v, i) for v, i in itens if i not in cancelados]
    n = len(rem)
    for a in range(n):
        va, ia = rem[a]
        if ia in cancelados:
            continue
        for b in range(a + 1, n):
            if ia in cancelados:      # já entrou num trio: não reaproveitar
                break
            vb, ib = rem[b]
            if ib in cancelados:
                continue
            for c in range(b + 1, n):
                vc, ic = rem[c]
                if ic in cancelados:
                    continue
                if abs(va + vb + vc) < tolerancia:
                    cancelados.update([ia, ib, ic])
                    break

    # Passagem 3 — grupos de quatro da mesma data que somam zero
    # (ex.: dois documentos de VPD contra dois de VPA, com valores diferentes).
    # Compara somas de duas a duas, em centavos, para não depender de arredondamento.
    por_data = defaultdict(list)
    for v, i in itens:
        if i not in cancelados:
            por_data[docs[i]["DATA"]].append((round(v * 100), i))

    for grupo in por_data.values():
        somas = defaultdict(list)   # soma em centavos -> pares já vistos
        for a, (va, ia) in enumerate(grupo):
            for vb, ib in grupo[a + 1:]:
                if ia in cancelados or ib in cancelados:
                    continue
                for ic, id_ in somas.get(-(va + vb), []):
                    if not {ia, ib, ic, id_} & cancelados and len({ia, ib, ic, id_}) == 4:
                        cancelados.update([ia, ib, ic, id_])
                        break
                else:
                    somas[va + vb].append((ia, ib))

    return [docs[i] for _, i in itens if i not in cancelados]


# ─── HTML do e-mail ───────────────────────────────────────────────────────────
def montar_email_html(docs, data_hora, inicio):
    div_global  = round(sum(float(d["DIV"]) for d in docs), 2)
    n_docs      = len(docs)
    exibir      = docs[:MAX_DOCS_EMAIL]
    restantes   = n_docs - len(exibir)
    periodo_ini = inicio.strftime("%d/%m/%Y")
    periodo_fim = date.today().strftime("%d/%m/%Y")

    linhas_docs = ""
    for i, d in enumerate(exibir):
        gestao     = fmt_gestao(d["COGESTAO"])
        ug         = str(d["COUG"])
        noug       = (d["NOUG"]     or "").strip()
        nogest     = (d["NOGESTAO"] or "").strip()
        nudoc      = str(d["NUDOCUMENTO"] or "")
        data_lanc  = str(d["DATA"] or "—")
        div        = d["DIV"]
        bg         = "#f9f9f9" if i % 2 else "#ffffff"
        emit_label = f"{gestao}-{ug}"
        emit_nome  = f"{nogest} · {noug}" if nogest else noug
        linhas_docs += f"""
    <tr style="background:{bg}">
      <td style="font-family:monospace;white-space:nowrap">{emit_label}</td>
      <td style="font-size:11px;color:#6b7a99">{emit_nome}</td>
      <td style="font-family:monospace;white-space:nowrap">{nudoc}</td>
      <td style="white-space:nowrap;color:#6b7a99">{data_lanc}</td>
      <td style="text-align:right;font-family:monospace;color:{cor_valor(div)}">
        <b>{brl(div)}</b>
      </td>
    </tr>"""

    nota_restantes = ""
    if restantes > 0:
        nota_restantes = (f'<p style="font-size:11px;color:#6b7a99;margin-top:4px">'
                          f'Exibindo {len(exibir)} de {n_docs} documentos.</p>')

    tabela_docs = f"""
<table border="1" cellpadding="7" cellspacing="0"
       style="border-collapse:collapse;font-size:12px;width:100%">
  <thead style="background:#162550;color:#c8d8ec">
    <tr>
      <th style="text-align:left;white-space:nowrap">Gestão-UG Emitente</th>
      <th style="text-align:left">Nome</th>
      <th style="text-align:left;white-space:nowrap">Nº Documento</th>
      <th style="text-align:left;white-space:nowrap">Data Lanç.</th>
      <th style="text-align:right;white-space:nowrap">Divergência</th>
    </tr>
  </thead>
  <tbody>{linhas_docs}
  </tbody>
  <tfoot>
    <tr style="background:#e8f0f8">
      <td colspan="4"><b>Total</b></td>
      <td style="text-align:right;font-family:monospace;color:{cor_valor(div_global)}">
        <b>{brl(div_global)}</b>
      </td>
    </tr>
  </tfoot>
</table>
{nota_restantes}"""

    return f"""<html><body style="font-family:Arial,sans-serif;font-size:13px;color:#1a2033;max-width:900px">
<p>Prezados,</p>
<p>O monitoramento automático das transferências intragovernamentais identificou
documento(s) com divergência entre as contas 35XX2XXXX (VPD — Transferências
Intragovernamentais Concedidas) e 45XX2XXXX (VPA — Transferências
Intragovernamentais Recebidas), não compensada pelas demais VPD e VPA intra do
próprio documento nem por outro documento. Lançamentos desde {periodo_ini}.</p>

<h3 style="font-size:13px;margin-bottom:6px;color:#0d1b3e">Documentos que contribuem para a divergência</h3>
{tabela_docs}

<br>
<p style="font-size:11px;color:#6b7a99">
  Esta mensagem é gerada automaticamente. Verificação realizada em {data_hora}.
</p>
</body></html>"""


# ─── Envio ou pré-visualização ────────────────────────────────────────────────
def enviar_ou_preview(html, dry_run):
    data_hoje = date.today().strftime("%d/%m/%Y")
    assunto   = (f"ALERTA CONTÁBIL — Transferências Intragovernamentais "
                 f"(35XX2 × 45XX2) — {data_hoje}")
    if dry_run:
        preview = PASTA / "transferencias_intra_email_preview.html"
        preview.write_text(html, encoding="utf-8")
        print(f"  [DRY-RUN] E-mail salvo: {preview}")
        print(f"  [DRY-RUN] Assunto seria: {assunto}")
        print(f"  [DRY-RUN] Destinatários: {', '.join(DESTINATARIOS)}")
        return

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds   = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    service = build("gmail", "v1", credentials=creds)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = assunto
    msg["From"]    = REMETENTE
    msg["To"]      = ", ".join(DESTINATARIOS)
    msg.attach(MIMEText(html, "html", "utf-8"))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
    print(f"  Alerta enviado para: {', '.join(DESTINATARIOS)}")


# ─── Principal ────────────────────────────────────────────────────────────────
def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true",
                   help="Não envia e-mail; salva pré-visualização em arquivo")
    a = p.parse_args()

    inicio    = INICIO_MONITORAMENTO
    data_hora = datetime.now().strftime("%d/%m/%Y às %H:%M")

    print(f"[{datetime.now():%H:%M:%S}] Verificando transferências intragovernamentais "
          f"(35XX2 × 45XX2, a partir de {inicio.strftime('%d/%m/%Y')})…")

    oracledb.init_oracle_client(lib_dir=INSTANT_CLIENT_DIR)

    with oracledb.connect(user=ORACLE_USER, password=ORACLE_PASS,
                          dsn=ORACLE_DSN) as conn:
        cur = conn.cursor()

        cur.execute(SQL_DOCS, inicio=inicio)
        cols = [c[0] for c in cur.description]
        encontrados = [dict(zip(cols, row)) for row in cur.fetchall()]

    docs = filtrar_contribuintes(encontrados)
    print(f"  {len(encontrados)} documento(s) divergente(s); "
          f"{len(encontrados) - len(docs)} anulado(s) entre si.")

    if not docs:
        print("  [OK] Nenhum documento a alertar. Nenhum e-mail enviado.")
        return

    for d in docs:
        print(f"    {fmt_gestao(d['COGESTAO'])}-{d['COUG']}  "
              f"{d['NUDOCUMENTO']}  {brl(d['DIV'])}")

    html = montar_email_html(docs, data_hora, inicio)
    enviar_ou_preview(html, a.dry_run)
    print("  Concluído.")


if __name__ == "__main__":
    main()
