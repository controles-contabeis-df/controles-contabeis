"""
Art. 42 da LRF — Suficiência de Disponibilidade de Caixa — SIGGO/Oracle

Painel com duas abas, equivalentes às do arquivo painel_lrf_consolidado_oficial.xlsx
(trabalho desenvolvido pelo colega):
  1. Painel Executivo & Cenários (matriz de 6 cenários, destinação, gestão, gráficos)
  2. Anexo I — Obrigações sem Empenho por UG (conta 863210000)

A consulta SQL é a do colega (Art 42 LRF - 20h10.xlsx), sem alteração de regra: apenas foram
acrescentados nomes (UG, órgão, gestão) para exibição. Granularidade: UG x Gestão x Fonte.

Contas (VSALDOCONTABIL):
  721190300           Disponibilidade Real            (devedora:  D - C)  fonte = 9 primeiros dígitos da conta corrente
  622110000           Crédito Disponível              (credora:   C - D)  fonte = posições 24-32 da célula orçamentária
  622130100           Empenhos a Liquidar             (credora:   C - D)  fonte = posições 24-32 (ou 1-9 se curta)
  863210000           Obrigações s/ Autorização Orç.  (credora:   C - D)  fonte = posições 5-13 (ano + fonte)

Uso:
    python extrair_lrf_art_42.py              (gera o HTML localmente, NÃO publica)
    python extrair_lrf_art_42.py --push       (publica no GitHub; só após validação)
"""

import argparse
import base64
import gzip
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import oracledb
import pandas as pd
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

ORACLE_USER = os.environ["ORACLE_USER"]
ORACLE_PASS = os.environ["ORACLE_PASS"]
ORACLE_DSN  = os.environ["ORACLE_DSN"]
SCHEMA      = "MIL2026."

GITHUB_TOKEN  = os.environ.get("GITHUB_TOKEN", "")
GITHUB_USER   = os.environ.get("GITHUB_USER", "")
GITHUB_REPO   = os.environ.get("GITHUB_REPO", "")
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main")

ARQUIVO_HTML = "lrf_art_42.html"

# ── SQL (regras do colega, preservadas) ────────────────────────────────────────
SQL = """
WITH fontes AS (
    SELECT COFONTE, NOFONTE, INFONTETESOURO, INDESTINACAO
    FROM {schema}FONTERECURSO
),
saldos_extraidos AS (
    SELECT
        s.COUG,
        s.COGESTAO,
        s.COCONTACONTABIL,
        /* Categoria + Grupo da ND (2 dígitos: 31, 32, 33, 44, 45, 46...) = posições 33-34 da célula da NE */
        CASE WHEN s.COCONTACONTABIL = 622130100
             THEN SUBSTR(s.COCONTACORRENTE, 33, 2) END AS GRUPO_ND,
        CASE
            WHEN s.COCONTACONTABIL = 721190300
                THEN TO_NUMBER(SUBSTR(TRIM(s.COCONTACORRENTE), 1, 9))
            WHEN s.COCONTACONTABIL = 622110000
                THEN TO_NUMBER(SUBSTR(s.COCONTACORRENTE, 24, 9))
            WHEN s.COCONTACONTABIL = 622130100
                THEN CASE
                    WHEN LENGTH(TRIM(s.COCONTACORRENTE)) >= 32
                        THEN TO_NUMBER(SUBSTR(s.COCONTACORRENTE, 24, 9))
                    ELSE TO_NUMBER(SUBSTR(TRIM(s.COCONTACORRENTE), 1, 9))
                END
            WHEN s.COCONTACONTABIL = 863210000
                THEN TO_NUMBER(SUBSTR(TRIM(s.COCONTACORRENTE), 5, 9))
            ELSE TO_NUMBER(SUBSTR(TRIM(s.COCONTACORRENTE), 1, 9))
        END AS COFONTE,
        ROUND(SUM(CASE WHEN s.COCONTACONTABIL = 721190300
                       THEN (s.VADEBITO - s.VACREDITO) ELSE 0 END), 2) AS DISP_REAL,
        ROUND(SUM(CASE WHEN s.COCONTACONTABIL = 622110000
                       THEN (s.VACREDITO - s.VADEBITO) ELSE 0 END), 2) AS CRED_DISP,
        ROUND(SUM(CASE WHEN s.COCONTACONTABIL = 622130100
                       THEN (s.VACREDITO - s.VADEBITO) ELSE 0 END), 2) AS NES_A_LIQUIDAR,
        ROUND(SUM(CASE WHEN s.COCONTACONTABIL = 863210000
                       THEN (s.VACREDITO - s.VADEBITO) ELSE 0 END), 2) AS OBRIG_SEM_AUT
    FROM {schema}VSALDOCONTABIL s
    WHERE s.COCONTACONTABIL IN (721190300, 622110000, 622130100, 863210000)
    GROUP BY s.COUG, s.COGESTAO, s.COCONTACONTABIL, s.COCONTACORRENTE,
             CASE WHEN s.COCONTACONTABIL = 622130100 THEN SUBSTR(s.COCONTACORRENTE, 33, 2) END
),
demonstrativo AS (
    SELECT
        e.COUG,
        e.COGESTAO,
        e.COFONTE,
        e.GRUPO_ND,
        COALESCE(f.NOFONTE, 'FONTE NÃO CADASTRADA') AS NOME_FONTE,
        CASE WHEN f.INFONTETESOURO = 'S' OR SUBSTR(TO_CHAR(e.COFONTE), 1, 1) = '1'
             THEN 'SIM' ELSE 'NÃO' END AS FONTE_TESOURO,
        CASE
            WHEN SUBSTR(TO_CHAR(e.COFONTE), 1, 1) IN ('1', '2', '7') THEN 'EXERCÍCIO'
            WHEN SUBSTR(TO_CHAR(e.COFONTE), 1, 1) IN ('3', '4', '8') THEN 'SUPERÁVIT'
            ELSE 'EXTRAORÇAMENTÁRIA'
        END AS ORIGEM,
        CASE
            WHEN SUBSTR(TO_CHAR(e.COFONTE), 1, 1) = '9'
              OR e.COFONTE IN (900000000, 973000000, 999000000) THEN 'EXTRAORÇAMENTÁRIA'
            WHEN e.COFONTE IN (100000000, 300000000)
              OR SUBSTR(TO_CHAR(e.COFONTE), 1, 3) IN ('100', '300')
              OR f.INDESTINACAO = 1 THEN 'ORDINÁRIA'
            ELSE 'VINCULADA'
        END AS DESTINACAO,
        SUM(e.DISP_REAL)      AS DISP_REAL,
        SUM(e.CRED_DISP)      AS CRED_DISP,
        SUM(e.NES_A_LIQUIDAR) AS NES_A_LIQUIDAR,
        SUM(e.OBRIG_SEM_AUT)  AS OBRIG_SEM_AUT
    FROM saldos_extraidos e
    LEFT JOIN fontes f ON f.COFONTE = e.COFONTE
    WHERE e.COFONTE IS NOT NULL
    GROUP BY e.COUG, e.COGESTAO, e.COFONTE, e.GRUPO_ND, f.NOFONTE, f.INFONTETESOURO, f.INDESTINACAO
)
SELECT
    d.COUG,
    TRIM(ug.NOUG)        AS NOUG,
    ug.COORGAO,
    TRIM(o.NOORGAO)      AS NOORGAO,
    d.COGESTAO,
    TRIM(g.NOGESTAO)     AS NOGESTAO,
    d.COFONTE,
    TRIM(d.NOME_FONTE)   AS NOFONTE,
    d.FONTE_TESOURO,
    d.ORIGEM,
    d.DESTINACAO,
    d.GRUPO_ND,
    d.DISP_REAL,
    d.CRED_DISP,
    d.NES_A_LIQUIDAR,
    d.OBRIG_SEM_AUT
FROM demonstrativo d
LEFT JOIN {schema}UNIDADEGESTORA ug ON ug.COUG = d.COUG
LEFT JOIN {schema}ORGAO o           ON o.COORGAO = ug.COORGAO
LEFT JOIN {schema}GESTAO g          ON g.COGESTAO = d.COGESTAO
ORDER BY d.COUG, d.COGESTAO, d.COFONTE
"""

# ── HTML ───────────────────────────────────────────────────────────────────────
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Art. 42 da LRF — Disponibilidade de Caixa — SIGGO</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --navy:#0d1b3e;--navy-light:#1e3267;--teal:#0090a8;--teal-light:#00b8d4;
  --surface:#fff;--bg:#f2f5f9;--border:#dce3ed;--row-alt:#f7f9fc;--hover:#eaf4f7;
  --text:#1a2033;--muted:#6b7a99;--red:#c0392b;--green:#1a7a44;--amber:#b7791f;
  --blue:#2f5597;--gray:#8c8c8c;--radius:10px;--shadow:0 2px 12px rgba(13,27,62,.10);
}
body{font-family:'Segoe UI',system-ui,Arial,sans-serif;background:var(--bg);color:var(--text);font-size:13px;min-height:100vh}
header{background:linear-gradient(135deg,var(--navy) 0%,var(--navy-light) 100%);color:#fff;padding:0 28px;height:58px;display:flex;align-items:center;justify-content:space-between;box-shadow:0 3px 16px rgba(13,27,62,.35);position:sticky;top:0;z-index:100}
.hlogo{width:32px;height:32px;background:#0090a8;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:16px;flex-shrink:0;margin-right:14px}
header h1{font-size:14px;font-weight:700;letter-spacing:.3px}
header h1 span{font-weight:400;color:#9ab0cc;font-size:12px;display:block;margin-top:1px}
#ts{font-size:11px;color:#7a99bb;white-space:nowrap}
.voltar{font-size:11px;color:#7a99bb;text-decoration:none;margin-left:20px;opacity:.8}
.voltar:hover{opacity:1}
.aviso{background:#fff8e6;border-bottom:1px solid #f0c060;padding:8px 28px;font-size:11.5px;color:#7a5c00;display:flex;gap:8px;line-height:1.5}
.aviso details{flex:1}.aviso summary{cursor:pointer;font-weight:600}
.aviso ul{margin:6px 0 2px 18px}.aviso li{margin-bottom:3px}
.tabs{background:#e4ecf6;border-bottom:2px solid var(--navy);padding:12px 28px 0;display:flex;gap:6px;flex-wrap:wrap}
.tab{padding:11px 22px;font-size:13px;font-weight:700;color:var(--navy-light);background:#cfdcee;border:1px solid #b6c7de;border-bottom:none;border-radius:10px 10px 0 0;cursor:pointer;transition:background .15s}
.tab:hover{background:#bccfe8}
.tab.on{color:#fff;background:var(--navy);border-color:var(--navy);box-shadow:0 -3px 0 var(--teal-light) inset}
.fbar{background:var(--surface);border-bottom:1px solid var(--border);padding:12px 28px;display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.fg{display:flex;flex-direction:column;gap:4px}
.fg label{font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.6px}
.fg select,.fg input{border:1.5px solid var(--border);border-radius:6px;padding:7px 10px;font-size:12.5px;min-width:200px;background:#fff;color:var(--text)}
.fg select:focus,.fg input:focus{outline:none;border-color:var(--teal)}
.btns{display:flex;gap:8px;margin-left:auto}
.btn{border:none;border-radius:6px;padding:8px 16px;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap}
.btn:hover{opacity:.85}.btn-p{background:var(--teal);color:#fff}.btn-g{background:var(--border);color:var(--text)}
.pane{display:none;padding:18px 14px 40px}.pane.on{display:block}
.kpi-row{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:18px}
@media(max-width:900px){.kpi-row{grid-template-columns:1fr}}
.kpi{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:14px 18px;box-shadow:var(--shadow);position:relative;overflow:hidden;min-width:0}
.kpi::before{content:'';position:absolute;top:0;left:0;right:0;height:3px;background:linear-gradient(90deg,var(--teal),var(--teal-light))}
.kpi.ka::before{background:linear-gradient(90deg,var(--red),#e74c3c)}
.kpi.ko::before{background:linear-gradient(90deg,var(--green),#27ae60)}
.kpi.kw::before{background:linear-gradient(90deg,#f0a500,#ffcc44)}
.kl{font-size:11px;font-weight:700;color:var(--navy-light);text-transform:uppercase;letter-spacing:.4px;margin-bottom:6px;line-height:1.35}
.kl b{color:var(--teal);font-weight:700;white-space:nowrap}
.kv{font-size:17px;font-weight:700;font-variant-numeric:tabular-nums}
.ks{font-size:10.5px;color:var(--muted);margin-top:4px}
.vp{color:var(--green)}.vn{color:var(--red)}.vz{color:var(--muted)}
.sec{margin:24px 0 10px;font-size:13px;font-weight:700;color:var(--navy);text-transform:uppercase;letter-spacing:.4px}
.sec small{display:block;text-transform:none;font-weight:400;color:var(--muted);letter-spacing:0;margin-top:2px;font-size:11.5px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);box-shadow:var(--shadow);padding:14px 16px;margin-bottom:14px}
.tw{border-radius:var(--radius);border:1px solid var(--border);overflow:auto;box-shadow:var(--shadow);background:#fff}
table{width:100%;border-collapse:collapse}
thead th{background:var(--navy);color:#c8d8ec;padding:10px 12px;font-size:11px;font-weight:600;text-align:right;letter-spacing:.2px;position:sticky;top:0}
thead th.l,td.l{text-align:left}
tbody td{padding:8px 12px;font-size:12.5px;border-bottom:1px solid var(--border);text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tbody tr:nth-child(even){background:var(--row-alt)}tbody tr:hover{background:var(--hover)}
td.l{white-space:normal}
tfoot td{background:#f0f4fb;font-weight:700;border-top:2px solid var(--teal);padding:9px 12px;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tfoot td:first-child{text-align:left}
.tgd tfoot td.gd{background:#dfe7f7}
.tgd tfoot td{padding:6px 4px;font-size:12px}
.tgd tfoot td.gdp{padding:4px 4px}
.tgd tfoot td{font-weight:600}
.tgd tfoot .gl{font-weight:400}
.tgd tfoot .gl.st{font-weight:700}
.badge{display:inline-block;border-radius:10px;padding:2px 9px;font-size:10.5px;font-weight:700}
.br{background:#fde8e6;color:var(--red)}.bg{background:#e8f5ee;color:var(--green)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}
@media(max-width:1000px){.grid2{grid-template-columns:1fr}}
svg text{font-family:'Segoe UI',system-ui,Arial,sans-serif}
.leg{display:flex;gap:16px;flex-wrap:wrap;font-size:11.5px;color:var(--text);margin-bottom:4px}
.leg i{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.grp{text-align:center!important;border-bottom:1px solid #26396b}
.gdbtn{margin-top:6px;background:#fff;color:#0d1b3e;border:none;border-radius:4px;padding:4px 10px;font-size:10.5px;font-weight:700;cursor:pointer;white-space:nowrap}
.gdbtn:hover{background:#e6ecf7}
.thsub{font-size:10px;font-weight:400;opacity:.8;text-transform:none;letter-spacing:0}
.tgd th,.tgd td{padding:6px 4px;font-size:12px}
.tgd th:first-child,.tgd td:first-child{min-width:110px;max-width:125px}
.tgd .badge{font-size:9.5px;padding:2px 6px;letter-spacing:0}
.tgd thead tr.gd th{background:#17285a;color:#c8d8ec;text-align:center}
.tgd thead tr.gd th.tot{background:#0d1b3e}
.tgd.cgd .gd{display:none}
.tgd td.gd{background:#e8eefa;vertical-align:middle}
.tgd td.gdp{padding:4px 4px}
.gl{display:flex;justify-content:space-between;gap:4px;font-size:12px;line-height:1.5;color:#1e3267}
.gl span:first-child{color:#3d4f7c;white-space:nowrap}
.gl span:last-child{font-variant-numeric:tabular-nums;white-space:nowrap}
.gl.st{border-top:1px solid #9fb2dd;margin-top:2px;padding-top:2px;font-weight:700;color:#0d1b3e}
.gl.st span:first-child{color:#0d1b3e}
.ctit{font-size:12px;font-weight:700;color:var(--navy);margin-bottom:6px}
.nota{font-size:11px;color:var(--muted);margin-top:8px;line-height:1.5}
@media print{header,.tabs,.fbar,.aviso,.btns{position:static}.pane{display:block!important;page-break-after:always}.fbar{display:none}}
</style>
</head>
<body>
<header>
  <div style="display:flex;align-items:center">
    <div class="hlogo">📊</div>
    <h1>ART. 42 DA LRF — DISPONIBILIDADE DE CAIXA
      <span>SIGGO · Exercício 2026 · Disponibilidade Real × Obrigações · Fim de mandato</span>
    </h1>
    <a class="voltar" href="index.html">← Painel inicial</a>
  </div>
  <div id="ts">Fonte: SIAC/SIGGO em {timestamp}</div>
</header>

<div class="aviso">
  <span>ℹ️</span>
  <details>
    <summary>Base legal e metodologia (clique para abrir)</summary>
    <ul>
      <li><strong>Art. 42, LC 101/2000:</strong> é vedado ao titular de Poder ou órgão do art. 20, nos dois últimos quadrimestres do mandato, contrair obrigação de despesa que não possa ser cumprida integralmente dentro dele, ou que tenha parcelas a pagar no exercício seguinte sem suficiente disponibilidade de caixa. No parágrafo único: na apuração da disponibilidade consideram-se os encargos e despesas compromissadas a pagar até o final do exercício.</li>
      <li><strong>Vinculações (arts. 8º, parágrafo único, e 50, I):</strong> recursos vinculados só cobrem o objeto de sua vinculação e a disponibilidade é escriturada de forma individualizada — por isso a suficiência deve ser verificada <u>por fonte</u>, não apenas no total.</li>
      <li><strong>Contas:</strong> Disponibilidade Real = 721190300 (D−C) · Empenhos a Liquidar = 622130100 (C−D) · Obrigações sem empenho = 863210000 (C−D) · Crédito Disponível = 622110000 (C−D). Fonte extraída da conta corrente conforme cada conta.</li>
      <li><strong>Saldo Estrito de Caixa</strong> = Disponibilidade Real − Empenhos a Liquidar − Obrigações sem Empenho. <strong>Saldo Líquido LRF</strong> = Saldo Estrito − Crédito Disponível (dedução conservadora adotada no modelo: considera que o crédito ainda não empenhado também poderá ser comprometido).</li>
      <li><strong>Origem:</strong> fontes iniciadas em 1, 2, 7 = Exercício; 3, 4, 8 = Superávit; demais = Extraorçamentária. <strong>Destinação:</strong> Ordinária (fontes 100/300 ou indicador de destinação 1), Vinculada ou Extraorçamentária (9xx). <strong>Tesouro:</strong> indicador da fonte (ou fonte iniciada em 1).</li>
      <li><strong>Limite do painel:</strong> o saldo é acumulado do exercício, sem separar o que foi contraído a partir de 1º/05 (início dos dois últimos quadrimestres); e o cálculo é por UG/fonte, não por Poder. É um indicador de suficiência, não o demonstrativo oficial (RGF, Anexo 5).</li>
    </ul>
  </details>
</div>

<div class="fbar">
  <div class="fg"><label>Órgão</label><select id="fo" onchange="aplicar()"><option value="">Todos</option></select></div>
  <div class="fg"><label>Unidade Gestora</label><input id="fu" list="lu" placeholder="Código ou nome…" oninput="aplicar()"><datalist id="lu"></datalist></div>
  <div class="btns">
    <button class="btn btn-g" onclick="limpar()">↺ Limpar filtros</button>
    <button class="btn btn-g" onclick="window.print()">🖨 Imprimir / PDF</button>
    <button class="btn btn-p" onclick="exportar()">↓ Exportar CSV (base)</button>
  </div>
</div>

<div class="tabs">
  <div class="tab" id="t1" onclick="aba(1)">📊 Painel Executivo &amp; Cenários</div>
  <div class="tab on" id="t2" onclick="aba(2)">📋 Demonstrativo de Obrigações sem Empenho por Unidade Gestora</div>
</div>

<!-- ═════════ ABA 1 ═════════ -->
<div class="pane" id="p1">
  <div class="kpi-row" id="kpis"></div>

  <div class="sec">1. Matriz de simulação de cenários do Art. 42
    <small>Com e sem a conta de obrigações sem empenho (863210000). Saldo Líquido LRF já deduz o Crédito Disponível (622110000).</small></div>
  <div class="tw"><table id="tcen" class="tgd cgd"><thead>
    </thead><tbody></tbody></table></div>
  <p class="nota" id="notagd"></p>
  <div class="card" style="margin-top:14px"><div class="ctit">Cenários: disponibilidade × obrigações (R$ bilhões)</div><div id="legcen"></div>
    <div id="gcen"></div></div>

  <div class="sec">2. Por tipo de destinação de recursos <small>Ordinários × Vinculados × Extraorçamentários</small></div>
    <div class="tw"><table id="tdes" class="tgd cgd"><thead></thead><tbody></tbody><tfoot></tfoot></table></div>

  <div class="sec">3. Por gestão dos recursos <small>Tesouro × Não Tesouro (autarquias, fundos, empresas)</small></div>
    <div class="tw"><table id="tges" class="tgd cgd"><thead></thead><tbody></tbody><tfoot></tfoot></table></div>
  <div class="grid2" style="margin-top:14px">
    <div class="card"><div class="ctit">Disponibilidade × obrigações por destinação (R$ bilhões)</div><div id="legdes"></div><div id="gdes"></div></div>
    <div class="card"><div class="ctit">Disponibilidade × obrigações por gestão (R$ bilhões)</div><div id="legges"></div><div id="gges"></div></div>
  </div>

  <div class="sec">4. Fontes com insuficiência de caixa <small>Maiores saldos estritos negativos por fonte (sem compensação entre fontes — arts. 8º e 50, I, da LRF)</small></div>
  <div class="grid2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.3fr)">
    <div class="card"><div class="ctit">Maiores insuficiências por fonte (R$ milhões)</div><div id="gfon"></div></div>
    <div class="tw" style="max-height:420px"><table id="tfon"><thead><tr><th class="l">Fonte</th><th>Disp. Real</th><th>Empenhos a Liq.</th><th>Obrig. s/ Emp.</th><th>Saldo Estrito</th></tr></thead><tbody></tbody></table></div>
  </div>
  <p class="nota" id="nota1"></p>
</div>

<!-- ═════════ ABA 2 ═════════ -->
<div class="pane on" id="p2">
  <div class="sec">Demonstrativo de Obrigações sem Empenho por Unidade Gestora
    <small>Saldo Líquido LRF = Disp. Real (721190300) − Obrig. s/ Empenho (863210000) − Crédito Disponível (622110000) − Empenhos a Liquidar (622130100).</small></div>
  <div class="fbar" style="border:1px solid var(--border);border-radius:var(--radius);margin-bottom:14px;padding:10px 14px">
    <div class="fg"><label>UGs exibidas</label><select id="fv" onchange="render()"><option value="com">Somente UGs com obrigações sem empenho (863210000)</option><option value="todas">Todas as UGs com saldo nas contas do Art. 42</option></select></div>
    <div class="nota" id="notaane" style="margin:0;flex:1;min-width:260px"></div></div>
  <div class="card"><div class="ctit" id="tane_tit"></div><div id="gane"></div></div>
  <div class="tw"><table id="tane"><thead><tr>
    <th class="l">Unidade Gestora / Órgão</th><th>Obrig. s/ Empenho<br>(863210000) <b>(a)</b></th><th>Disponibilidade Real Total<br>(721190300) <b>(b)</b></th>
    <th>Crédito Disponível Total<br>(622110000) <b>(c)</b></th><th>Empenhos a Liquidar<br>(622130100) <b>(d)</b></th><th>Saldo Líquido LRF<br><span class="thsub">= (b) − (a) − (c) − (d)</span></th><th>Indicador de Suficiência</th></tr></thead><tbody></tbody><tfoot></tfoot></table></div>
  <div style="margin-top:10px"><button class="btn btn-p" onclick="exportarAnexo()">↓ Exportar Demonstrativo (CSV)</button></div>
</div>

<script>
const DADOS_B64={dados_b64};
let ALL=[],fil=[];
const brl=v=>{const r=Math.round(Number(v)*100)/100;return(r||0).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});};
const num=v=>{const r=Math.round(Number(v)*100)/100;return(r||0).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});};
const mi=v=>(v/1e6).toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1});
const vc=v=>Math.abs(v)<0.005?'vz':v>0?'vp':'vn';
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const badge=v=>v>=0?'<span class="badge bg">CUMPRE</span>':'<span class="badge br">INSUFICIENTE</span>';
const badge2=v=>v>=0?'<span class="badge bg">SUFICIENTE</span>':'<span class="badge br">INSUFICIENTE</span>';

async function decomp(b64){
  const bin=atob(b64),bytes=new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
  const ds=new DecompressionStream('gzip');const w=ds.writable.getWriter();w.write(bytes);w.close();
  const chunks=[];const rd=ds.readable.getReader();
  while(true){const{done,value}=await rd.read();if(done)break;chunks.push(value);}
  const arr=new Uint8Array(chunks.reduce((s,c)=>s+c.length,0));let o=0;chunks.forEach(c=>{arr.set(c,o);o+=c.length;});
  return JSON.parse(new TextDecoder().decode(arr));
}

/* agregação: soma colunas numéricas */
const GD_COR=['31','32','33'],GD_CAP=['44','45','46'];
const GD_NOME={'31':'Pessoal e Encargos','32':'Juros e Encargos','33':'Outras Correntes','44':'Investimentos','45':'Inversões Financ.','46':'Amortização'};
const GD_FULL={'31':'Pessoal e Encargos Sociais','32':'Juros e Encargos da Dívida','33':'Outras Despesas Correntes','44':'Investimentos','45':'Inversões Financeiras','46':'Amortização da Dívida'};
function gdCols(l){
  const g=k=>l.g[k]||0,ne=l.ne??l.n;
  const pilha=(ks,rot)=>{
    const sub=ks.reduce((a,k)=>a+g(k),0);
    return '<td class="gd gdp">'+ks.map(k=>`<div class="gl" title="${GD_FULL[k]} (${k})"><span>${GD_NOME[k]} (${k})</span><span>${num(g(k))}</span></div>`).join('')
      +`<div class="gl st"><span>${rot}</span><span>${num(sub)}</span></div></td>`;
  };
  return pilha(GD_COR,'Subtotal Correntes')+pilha(GD_CAP,'Subtotal Capital')+`<td><b>${num(ne)}</b></td>`;
}
function theadGD(prim,sub){
  return `<tr><th class="l" rowspan="2">${prim}${sub?`<br><span class="thsub">${sub}</span>`:''}</th><th rowspan="2">Disponibilidade Real<br>(721190300)</th>
    <th class="grp thne" colspan="1"><span class="thne_t">Empenhos a Liquidar<br>(622130100)</span><br><button type="button" class="gdbtn" onclick="toggleGD()">▶ Detalhar por grupo de despesa</button></th>
    <th rowspan="2">Obrig. s/ Empenho<br>(863210000)</th><th rowspan="2">Saldo Estrito de Caixa</th><th rowspan="2">Crédito Disponível<br>(622110000)</th><th rowspan="2">Saldo Líquido LRF</th><th rowspan="2">Situação</th></tr>
    <tr class="gd"><th class="grp2">Despesas Correntes</th><th class="grp2">Despesas de Capital</th><th class="tot">Total Empenhos a Liquidar</th></tr>`;
}
function toggleGD(){
  const off=!document.querySelector('.tgd').classList.contains('cgd');
  document.querySelectorAll('.tgd').forEach(t=>{
    t.classList.toggle('cgd',off);
    t.querySelector('.thne').colSpan=off?1:3;
    t.querySelector('.thne_t').innerHTML=off?'Empenhos a Liquidar<br>(622130100)':'Empenhos a Liquidar (622130100) — por Grupo de Natureza da Despesa';
    t.querySelector('.gdbtn').textContent=off?'▶ Detalhar por grupo de despesa':'▼ Ocultar detalhamento';
  });
}
function soma(rows){
  const t={d:0,c:0,n:0,o:0,g:{}};
  rows.forEach(r=>{t.d+=r.d;t.c+=r.c;t.n+=r.n;t.o+=r.o;if(r.n&&r.gn)t.g[r.gn]=(t.g[r.gn]||0)+r.n;});
  t.est=t.d-t.n-t.o;t.liq=t.est-t.c;return t;
}
const ESQ={
  1:r=>r.or==='EXERCÍCIO',2:r=>r.or==='SUPERÁVIT',3:r=>true};

/* ── gráficos SVG (largura real do contêiner, fontes fixas em px) ── */
const C={disp:'#2b6cb0',obr:'#a0aec0',pos:'#2f9e6e',neg:'#c0392b',obrig86:'#dd8a2e',txt:'#2d3748',mut:'#718096',grid:'#e2e8f0'};
const CHARTS={};
const leg=(id,itens)=>{document.getElementById(id).innerHTML='<div class="leg">'+itens.map(i=>`<span><i style="background:${i[0]}"></i>${i[1]}</span>`).join('')+'</div>';};
function barrasAgrupadas(cats,series,cores,w,h){
  const m={l:42,r:10,t:16,b:cats[0].length>1?42:28},iw=w-m.l-m.r,ih=h-m.t-m.b;
  const all=series.flat();let mx=Math.max(0,...all),mn=Math.min(0,...all);
  if(mx===mn)mx=1;
  const raw=(mx-mn)/4,pw=Math.pow(10,Math.floor(Math.log10(raw))),f=raw/pw,step=(f<=1?1:f<=2?2:f<=2.5?2.5:f<=5?5:10)*pw;
  mx=Math.ceil(mx/step)*step;mn=Math.floor(mn/step)*step;
  const y=v=>m.t+ih*(1-(v-mn)/(mx-mn));
  const bi=(v,d)=>(v/1e9).toLocaleString('pt-BR',{minimumFractionDigits:0,maximumFractionDigits:d});
  let s=`<svg width="${w}" height="${h}" role="img">`;
  for(let v=mn;v<=mx+step/1e6;v+=step){s+=`<line x1="${m.l}" x2="${w-m.r}" y1="${y(v)}" y2="${y(v)}" stroke="${C.grid}"/><text x="${m.l-6}" y="${y(v)+4}" font-size="11" fill="${C.mut}" text-anchor="end">${bi(v,2)}</text>`;}
  s+=`<line x1="${m.l}" x2="${w-m.r}" y1="${y(0)}" y2="${y(0)}" stroke="${C.txt}"/>`;
  const gw=iw/cats.length,bw=Math.min(34,(gw*.74)/series.length);
  cats.forEach((c,i)=>{
    const x0=m.l+gw*i+(gw-bw*series.length)/2;
    series.forEach((sr,k)=>{
      const v=sr[i],top=y(Math.max(v,0)),hh=Math.max(Math.abs(y(v)-y(0)),1);
      const col=Array.isArray(cores[k])?(v>=0?cores[k][0]:cores[k][1]):cores[k];
      s+=`<rect x="${x0+bw*k}" y="${top}" width="${bw-3}" height="${hh}" fill="${col}" rx="2"><title>${esc(c.join(' '))} — ${brl(v)}</title></rect>`;
      if(bw>=24)s+=`<text x="${x0+bw*k+(bw-3)/2}" y="${v>=0?top-4:top+hh+12}" font-size="10" fill="${C.txt}" text-anchor="middle">${bi(v,2)}</text>`;
    });
    c.forEach((ln,j)=>{s+=`<text x="${m.l+gw*i+gw/2}" y="${h-m.b+16+j*13}" font-size="11" fill="${C.txt}" text-anchor="middle" font-weight="${j?400:600}">${esc(ln)}</text>`;});
  });
  return s+'</svg>';
}
function barrasH(itens,w,corFn,valFn){
  const rowH=24,lab=Math.round(Math.min(w*.40,300)),m={l:lab,r:Math.round(Math.min(w*.34,230)),t:4,b:4},h=m.t+m.b+itens.length*rowH,iw=Math.max(40,w-m.l-m.r);
  const mx=Math.max(1,...itens.map(i=>Math.abs(i.v))),mc=Math.floor((lab-10)/6.2);
  let s=`<svg width="${w}" height="${h}" role="img">`;
  itens.forEach((it,i)=>{
    const y=m.t+i*rowH,bw=Math.abs(it.v)/mx*iw;
    s+=`<text x="${lab-8}" y="${y+rowH/2+4}" font-size="11" fill="${C.txt}" text-anchor="end">${esc(it.rot.length>mc?it.rot.slice(0,mc-1)+'…':it.rot)}</text>`;
    s+=`<rect x="${lab}" y="${y+4}" width="${Math.max(bw,1.5)}" height="${rowH-9}" fill="${corFn(it)}" rx="2"><title>${esc(it.rot)} — ${brl(it.v)}</title></rect>`;
    s+=`<text x="${lab+bw+6}" y="${y+rowH/2+4}" font-size="11" fill="${C.txt}">${valFn(it,w)}</text>`;
  });
  return s+'</svg>';
}
const mim=v=>'R$ '+mi(v)+' mi';
function desenhar(){Object.entries(CHARTS).forEach(([id,fn])=>{const el=document.getElementById(id);if(el&&el.offsetParent!==null){const w=Math.floor(el.clientWidth);if(w>200)fn(el,w);}});}
window.addEventListener('resize',desenhar);

/* ── filtros ── */
function aplicar(){
  const o=document.getElementById('fo').value,u=document.getElementById('fu').value.trim().toLowerCase();
  fil=ALL.filter(r=>(!o||r.norg===o)&&(!u||(r.ug+' '+r.nug).toLowerCase().includes(u)));
  render();
}
function limpar(){document.getElementById('fo').value='';document.getElementById('fu').value='';aplicar();}
function aba(n){[1,2].forEach(i=>{document.getElementById('p'+i).classList.toggle('on',i===n);document.getElementById('t'+i).classList.toggle('on',i===n);});desenhar();}

/* ── render ── */
function render(){
  const T=soma(fil);
  const kp=(cls,tit,v,sub)=>`<div class="kpi ${cls}"><div class="kl">${tit}</div><div class="kv ${vc(v)}">${brl(v)}</div><div class="ks">${sub}</div></div>`;
  document.getElementById('kpis').innerHTML=
    kp('',      'Disponibilidade Real <b>(721190300)</b>',T.d,'Caixa do ente, por fonte de recursos')
   +kp('',      'Empenhos a Liquidar <b>(622130100)</b>',T.n,'Compromissos orçamentários já empenhados e ainda não liquidados')
   +kp('kw',    'Obrigações sem Empenho <b>(863210000)</b>',T.o,'Passivo não empenhado (sem autorização orçamentária)')
   +kp(T.est>=0?'ko':'ka','Saldo Estrito de Caixa <b>(721190300 − 622130100 − 863210000)</b>',T.est,'Disponibilidade real menos empenhos a liquidar e obrigações sem empenho')
   +kp('',      'Crédito Disponível <b>(622110000)</b>',T.c,'Reserva orçamentária ainda não empenhada')
   +kp(T.liq>=0?'ko':'ka','Exposição LRF Final <b>(721190300 − 622130100 − 863210000 − 622110000)</b>',T.liq,'Saldo estrito deduzido do crédito disponível (Saldo Líquido LRF)');

  /* cenários */
  const orig={1:'Exercício Corrente',2:'Superávit Financeiro',3:'Consolidado Global (Exercício + Sup. + Extra)'};
  const lin=[];
  [[1,false],[2,false],[3,false],[1,true],[2,true],[3,true]].forEach(([k,com],i)=>{
    const t=soma(fil.filter(ESQ[k]));const ob=com?t.o:0;
    const est=t.d-t.n-ob,liq=est-t.c;
    lin.push({n:i+1,k,orig:orig[k],obr:com?'Empenhos + Obrig. s/ Empenho':'Somente Empenhos a Liquidar',d:t.d,ne:t.n,g:t.g,ob,est,c:t.c,liq,B:t.n+ob+t.c});
  });
  document.querySelector('#tcen tbody').innerHTML=lin.map(l=>`<tr><td class="l"><b>${l.n}</b> · ${l.orig}<br><span class="thsub" style="color:var(--muted)">${l.obr}</span></td>
    <td>${num(l.d)}</td>${gdCols(l)}<td>${num(l.ob)}</td><td class="${vc(l.est)}">${num(l.est)}</td><td>${num(l.c)}</td><td class="${vc(l.liq)}"><b>${num(l.liq)}</b></td><td>${badge(l.liq)}</td></tr>`).join('');
  {const t=soma(fil),known=[...GD_COR,...GD_CAP].reduce((a,k)=>a+(t.g[k]||0),0),out=t.n-known;
   document.getElementById('notagd').innerHTML='Grupo da natureza da despesa extraído das posições 33–34 da conta corrente da 622130100 (31 Pessoal · 32 Juros · 33 Outras Correntes · 44 Investimentos · 45 Inversões Financeiras · 46 Amortização).'+(Math.abs(out)>0.005?' <b class="vn">Atenção: '+brl(out)+' em grupos não previstos (ex.: 99 Reserva de Contingência), incluídos somente no total.</b>':'');}
  const LEG3=[[C.disp,'Disponibilidade Real (A)'],[C.obr,'Obrigações + Crédito Disponível (B)'],[C.pos,'Saldo Líquido LRF (A − B) · vermelho se negativo']];
  leg('legcen',LEG3);leg('legdes',LEG3);leg('legges',LEG3);
  CHARTS.gcen=(el,w)=>{el.innerHTML=barrasAgrupadas(
    lin.map(l=>[['Exercício','Superávit','Consolidado'][l.k-1],l.n<=3?'só empenhos':'+ sem empenho']),
    [lin.map(l=>l.d),lin.map(l=>l.B),lin.map(l=>l.liq)],[C.disp,C.obr,[C.pos,C.neg]],w,250);};

  /* destinação e gestão */
  const quadro=(sel,defs,chartId)=>{
    const rs=defs.map(([nome,curto,f])=>({nome,curto,...soma(fil.filter(f))}));
    const tot=soma(fil);
    document.querySelector(sel+' tbody').innerHTML=rs.map(r=>`<tr><td class="l">${r.nome}</td><td>${num(r.d)}</td>${gdCols(r)}<td>${num(r.o)}</td><td class="${vc(r.est)}">${num(r.est)}</td><td>${num(r.c)}</td><td class="${vc(r.liq)}"><b>${num(r.liq)}</b></td><td>${badge(r.liq)}</td></tr>`).join('');
    document.querySelector(sel+' tfoot').innerHTML=`<tr><td>TOTAL CONSOLIDADO</td><td>${num(tot.d)}</td>${gdCols(tot)}<td>${num(tot.o)}</td><td>${num(tot.est)}</td><td>${num(tot.c)}</td><td>${num(tot.liq)}</td><td>${badge(tot.liq)}</td></tr>`;
    CHARTS[chartId]=(el,w)=>{el.innerHTML=barrasAgrupadas(rs.map(r=>[r.curto]),
      [rs.map(r=>r.d),rs.map(r=>r.n+r.o+r.c),rs.map(r=>r.liq)],[C.disp,C.obr,[C.pos,C.neg]],w,230);};
  };
  quadro('#tdes',[['Recursos Ordinários (Tesouro Livre)','Ordinários',r=>r.de==='ORDINÁRIA'],['Recursos Vinculados (Saúde, Educ., etc.)','Vinculados',r=>r.de==='VINCULADA'],['Recursos Extraorçamentários','Extraorçamentários',r=>r.de==='EXTRAORÇAMENTÁRIA']],'gdes');
  quadro('#tges',[['Recursos sob Gestão do Tesouro','Tesouro',r=>r.te==='SIM'],['Recursos Não Tesouro (Autarquias / Fundos)','Não Tesouro',r=>r.te!=='SIM']],'gges');

  /* fontes */
  const mf={};
  fil.forEach(r=>{const k=r.f;(mf[k]=mf[k]||{f:r.f,nf:r.nf,rows:[]}).rows.push(r);});
  const fs=Object.values(mf).map(x=>({...x,...soma(x.rows)})).sort((a,b)=>a.est-b.est);
  const neg=fs.filter(x=>x.est<-0.005);
  document.querySelector('#tfon tbody').innerHTML=neg.map(x=>`<tr><td class="l"><b>${x.f}</b> · ${esc(x.nf)}</td><td>${num(x.d)}</td><td>${num(x.n)}</td><td>${num(x.o)}</td><td class="vn">${num(x.est)}</td></tr>`).join('')||'<tr><td class="l" colspan="5">Nenhuma fonte com insuficiência.</td></tr>';
  CHARTS.gfon=(el,w)=>{el.innerHTML=barrasH(neg.slice(0,12).map(x=>({rot:x.f+' · '+x.nf.replace(/\s+/g,' '),v:-x.est})),w,()=>C.neg,it=>mim(it.v));};
  const somaNeg=neg.reduce((a,x)=>a+x.est,0);
  document.getElementById('nota1').innerHTML=`Fontes com saldo estrito negativo: <b>${neg.length}</b> de ${fs.length} · soma das insuficiências: <b class="vn">${brl(somaNeg)}</b> (sem compensação entre fontes). Saldo estrito consolidado: <b class="${vc(T.est)}">${brl(T.est)}</b>. A diferença é a compensação que o total consolidado esconde.`;

  /* Demonstrativo de obrigações sem empenho por UG */
  const mu={};
  fil.forEach(r=>{(mu[r.ug]=mu[r.ug]||{ug:r.ug,nug:r.nug,norg:r.norg,rows:[]}).rows.push(r);});
  const todasUG=Object.values(mu).map(x=>{
    const t=soma(x.rows);
    return {...x,...t,l:t.d-t.o-t.c-t.n};
  });
  const modo=document.getElementById('fv').value;
  const com=todasUG.filter(x=>Math.abs(x.o)>0.005);
  const us=(modo==='com'?com:todasUG.filter(x=>Math.abs(x.d)+Math.abs(x.c)+Math.abs(x.n)+Math.abs(x.o)>0.005)).sort((a,b)=>(b.o-a.o)||(a.l-b.l));
  const nRA=todasUG.filter(x=>Math.abs(x.o)<=0.005&&/ADMINISTRA[ÇC][ÃA]O REGIONAL|REGI[ÃA]O ADMINISTRATIVA/i.test(x.nug)).length;
  document.getElementById('notaane').innerHTML=`<b>${com.length}</b> de <b>${todasUG.length}</b> UGs têm saldo na conta 863210000 (obrigações sem empenho). As demais${nRA?` (entre elas ${nRA} Administrações Regionais)`:''} não têm obrigações sem empenho e só aparecem na opção “Todas as UGs”.`;
  document.querySelector('#tane tbody').innerHTML=us.map(x=>`<tr><td class="l"><b>UG ${x.ug}</b> — ${esc(x.nug)}<br><span style="color:var(--muted);font-size:11px">${esc(x.norg)}</span></td><td>${num(x.o)}</td><td class="${vc(x.d)}">${num(x.d)}</td><td>${num(x.c)}</td><td>${num(x.n)}</td><td class="${vc(x.l)}"><b>${num(x.l)}</b></td><td>${badge2(x.l)}</td></tr>`).join('')||'<tr><td class="l" colspan="7">Nenhuma UG no filtro.</td></tr>';
  const ts=soma(us);const tl=ts.d-ts.o-ts.c-ts.n;
  document.querySelector('#tane tfoot').innerHTML=`<tr><td>TOTAL DAS UNIDADES GESTORAS (${us.length})</td><td>${num(ts.o)}</td><td>${num(ts.d)}</td><td>${num(ts.c)}</td><td>${num(ts.n)}</td><td>${num(tl)}</td><td>${badge2(tl)}</td></tr>`;
  const tit=document.getElementById('tane_tit');
  if(modo==='com'){
    tit.textContent='Obrigações sem empenho (863210000) por UG — R$ milhões';
    CHARTS.gane=(el,w)=>{el.innerHTML=barrasH(us.slice(0,12).map(x=>({rot:'UG '+x.ug+' · '+x.nug.replace(/\s+/g,' '),v:x.o,l:x.l})),w,()=>C.obrig86,(it,w)=>mim(it.v)+(w>760?' · saldo líq. '+(it.l<0?'−':'+')+mi(Math.abs(it.l))+' mi':''));};
  }else{
    tit.textContent='15 maiores insuficiências de Saldo Líquido LRF por UG — R$ milhões';
    const piores=us.filter(x=>x.l<-0.005).sort((a,b)=>a.l-b.l).slice(0,15);
    CHARTS.gane=(el,w)=>{el.innerHTML=barrasH(piores.map(x=>({rot:'UG '+x.ug+' · '+x.nug.replace(/\s+/g,' '),v:-x.l})),w,()=>C.neg,it=>mim(it.v));};
  }
  window._us=us;
  desenhar();
}

/* ── exportações ── */
function csv(nome,hdr,linhas){
  const cel=v=>typeof v==='number'?String(v).replace('.',','):'"'+String(v??'').replace(/"/g,'""')+'"';
  const a=Object.assign(document.createElement('a'),{href:URL.createObjectURL(new Blob(['\ufeff'+[hdr.join(';')].concat(linhas.map(l=>l.map(cel).join(';'))).join('\n')],{type:'text/csv;charset=utf-8'})),download:nome});
  a.click();URL.revokeObjectURL(a.href);
}
function exportar(){csv('lrf_art_42_base.csv',['UG','Nome UG','Órgão','Gestão','Fonte','Nome Fonte','Fonte Tesouro','Origem','Destinação','Disp. Real','Crédito Disponível','Empenhos a Liquidar','Obrig. s/ Empenho','Saldo Estrito','Saldo Líquido LRF'],
  fil.map(r=>[r.ug,r.nug,r.norg,r.g,r.f,r.nf,r.te,r.or,r.de,r.d,r.c,r.n,r.o,r.d-r.n-r.o,r.d-r.n-r.o-r.c]));}
function exportarAnexo(){csv('lrf_art_42_demonstrativo_obrig_sem_empenho.csv',['UG','Nome UG','Órgão','Obrig. s/ Empenho','Disp. Real','Crédito Disponível','Empenhos a Liquidar','Saldo Líquido LRF'],
  window._us.map(x=>[x.ug,x.nug,x.norg,x.o,x.d,x.c,x.n,x.d-x.o-x.c-x.n]));}

(async()=>{
  document.querySelector('#tcen thead').innerHTML=theadGD('Cenário','origem · obrigações');
  document.querySelector('#tdes thead').innerHTML=theadGD('Destinação');
  document.querySelector('#tges thead').innerHTML=theadGD('Gestão dos recursos');
  ALL=await decomp(DADOS_B64);
  const orgs=[...new Set(ALL.map(r=>r.norg))].sort();
  document.getElementById('fo').innerHTML='<option value="">Todos</option>'+orgs.map(o=>`<option>${esc(o)}</option>`).join('');
  const ugs={};ALL.forEach(r=>ugs[r.ug]=r.nug);
  document.getElementById('lu').innerHTML=Object.keys(ugs).sort().map(u=>`<option value="${u} ${esc(ugs[u])}">`).join('');
  aplicar();
})();
</script>
</body>
</html>
"""


# ── Helpers ────────────────────────────────────────────────────────────────────
def _normalizar(df: pd.DataFrame) -> list[dict]:
    out = []
    for r in df.to_dict(orient="records"):
        out.append({
            "ug":   str(int(r["COUG"])).zfill(6),
            "nug":  str(r["NOUG"] or "").strip(),
            "norg": str(r["NOORGAO"] or "Sem órgão").strip(),
            "g":    str(int(r["COGESTAO"])).zfill(5),
            "f":    str(int(r["COFONTE"])).zfill(9),
            "nf":   str(r["NOFONTE"] or "").strip(),
            "te":   r["FONTE_TESOURO"],
            "or":   r["ORIGEM"],
            "de":   r["DESTINACAO"],
            "gn":   str(r["GRUPO_ND"] or "").strip(),
            "d":    float(r["DISP_REAL"] or 0),
            "c":    float(r["CRED_DISP"] or 0),
            "n":    float(r["NES_A_LIQUIDAR"] or 0),
            "o":    float(r["OBRIG_SEM_AUT"] or 0),
        })
    return out


def _gzip_b64(data) -> str:
    j = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(gzip.compress(j.encode("utf-8"), compresslevel=9)).decode("ascii")


def gerar_html(df: pd.DataFrame) -> str:
    html = HTML_TEMPLATE
    html = html.replace("{dados_b64}", json.dumps(_gzip_b64(_normalizar(df))))
    html = html.replace("{timestamp}", datetime.now().strftime("%d/%m/%Y %H:%M"))
    return html


def publicar_github(caminho: str, mensagem_commit: str) -> None:
    if os.environ.get("NO_GIT_PUSH"):
        return
    pasta = Path(__file__).parent
    url_remote = f"https://{GITHUB_TOKEN}@github.com/{GITHUB_USER}/{GITHUB_REPO}.git"

    def git(*args):
        r = subprocess.run(["git", "-C", str(pasta)] + list(args), capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or r.stdout.strip())
        return r.stdout.strip()

    print(f"[{datetime.now():%H:%M:%S}] Publicando no GitHub...")
    try:
        git("remote", "set-url", "origin", url_remote)
    except RuntimeError:
        git("remote", "add", "origin", url_remote)
    git("add", caminho)
    try:
        git("commit", "-m", mensagem_commit)
    except RuntimeError as e:
        if "nothing to commit" not in str(e):
            raise
    git("pull", "--rebase", "--autostash", "origin", GITHUB_BRANCH)
    git("push", "origin", GITHUB_BRANCH)
    print(f"[{datetime.now():%H:%M:%S}] Publicado: https://{GITHUB_USER}.github.io/{GITHUB_REPO}/{caminho}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Art. 42 da LRF — disponibilidade de caixa.")
    parser.add_argument("--out", type=str, default=ARQUIVO_HTML)
    parser.add_argument("--push", action="store_true", default=False,
                        help="Publica no GitHub (use somente após validar o painel localmente)")
    args = parser.parse_args()

    oracledb.init_oracle_client(lib_dir=r"C:\oracle\instantclient_23_0")
    print(f"[{datetime.now():%H:%M:%S}] Conectando ao Oracle...")
    try:
        with oracledb.connect(user=ORACLE_USER, password=ORACLE_PASS, dsn=ORACLE_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(SQL.replace("{schema}", SCHEMA))
                df = pd.DataFrame(cur.fetchall(), columns=[c[0] for c in cur.description])
    except oracledb.DatabaseError as e:
        print(f"\nErro de banco de dados: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"  {len(df):,} registros (UG x Gestão x Fonte).")

    out = Path(args.out)
    out.write_text(gerar_html(df), encoding="utf-8")
    print(f"[{datetime.now():%H:%M:%S}] HTML salvo: {out} ({out.stat().st_size / 1_048_576:.2f} MB)")

    if args.push:
        publicar_github(ARQUIVO_HTML, f"chore: atualiza LRF art. 42 -- {datetime.now():%d/%m/%Y %H:%M}")

    brl = lambda v: f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    disp, cred, ne, ob = (float(df[c].sum()) for c in ("DISP_REAL", "CRED_DISP", "NES_A_LIQUIDAR", "OBRIG_SEM_AUT"))
    print("\n-- Resumo ---------------------------------------------------")
    print(f"  Disponibilidade Real   : {brl(disp)}")
    print(f"  Empenhos a Liquidar    : {brl(ne)}")
    print(f"  Obrig. s/ Empenho      : {brl(ob)}")
    print(f"  Saldo Estrito de Caixa : {brl(disp - ne - ob)}")
    print(f"  Crédito Disponível     : {brl(cred)}")
    print(f"  Saldo Líquido LRF      : {brl(disp - ne - ob - cred)}")
    print("-------------------------------------------------------------")


if __name__ == "__main__":
    main()
