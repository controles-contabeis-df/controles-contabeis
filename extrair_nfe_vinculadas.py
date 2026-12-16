"""
NF-e Vinculadas — SIGGO/Oracle
Extrai as chaves de acesso de NF-e vinculadas a documentos do SIGGO (NL, PP, OB, OC, OP)
e gera um HTML autocontido, no mesmo padrão visual dos demais painéis.

VERSÃO LOCAL: este script NÃO publica nada no GitHub.
(Quando o painel for validado, acrescentar a rotina de publicação junto aos demais painéis.)

Fonte principal: MIL2026.NFEVINCULADA (UG, gestão, documento, chave de acesso).
Apoio: NOTALANCAMENTO/NLEVENTO (NL), ORDEMBANCARIA (OB), PPEVENTO (PP),
       OBCANCELADA (OC), OPEVENTO (OP), CREDOR, UNIDADEGESTORA.

Uso:
    python extrair_nfe_vinculadas.py
    python extrair_nfe_vinculadas.py --out teste.html
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import oracledb
import pandas as pd
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

ORACLE_USER = os.environ["ORACLE_USER"]
ORACLE_PASS = os.environ["ORACLE_PASS"]
ORACLE_DSN = os.environ["ORACLE_DSN"]
SCHEMA = "MIL2026."

ARQUIVO_HTML = "nfe_vinculadas.html"

UF_IBGE = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL",
    "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR",
    "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}

SITUACAO_VALIDA = "Chave válida (NF-e)"
SITUACAO_OUTRO_MODELO = "Documento fiscal de outro modelo"
SITUACAO_INVALIDA = "Chave inválida"

# ── SQL ─────────────────────────────────────────────────────────────────────────
SQL_NFE = f"""
SELECT COUG, COGESTAO, TRIM(NUDOCVINCULO) AS NUDOC, COCHAVEACESSO AS CHAVE, ULTALTERACAO
FROM {SCHEMA}NFEVINCULADA
"""

# Valor da NL = valor da linha 1 de NLEVENTO (as demais linhas são contrapartidas/retenções)
SQL_NL = f"""
SELECT l.COUG, l.COGESTAO, TRIM(l.NUNL) AS NUDOC, l.DAEMISSAO AS DATA_DOC,
       l.INTIPOCREDOR, TRIM(l.COCREDOR) AS COCREDOR, TRIM(l.NUPROCESSO) AS PROCESSO
FROM {SCHEMA}NOTALANCAMENTO l
JOIN (SELECT DISTINCT COUG, COGESTAO, NUDOCVINCULO FROM {SCHEMA}NFEVINCULADA) n
  ON n.COUG = l.COUG AND n.COGESTAO = l.COGESTAO AND n.NUDOCVINCULO = l.NUNL
"""

SQL_NL_VALOR = f"""
SELECT e.COUG, e.COGESTAO, TRIM(e.NUNL) AS NUDOC, MAX(e.VALANCAMENTO) AS VALOR
FROM {SCHEMA}NLEVENTO e
JOIN (SELECT DISTINCT COUG, COGESTAO, NUDOCVINCULO FROM {SCHEMA}NFEVINCULADA) n
  ON n.COUG = e.COUG AND n.COGESTAO = e.COGESTAO AND n.NUDOCVINCULO = e.NUNL
WHERE e.NULINHA = 1
GROUP BY e.COUG, e.COGESTAO, e.NUNL
"""

SQL_OB = f"""
SELECT o.COUG, o.COGESTAO, TRIM(o.NUOB) AS NUDOC, o.DAEMISSAO AS DATA_DOC,
       o.INTIPOCREDOR, TRIM(o.COCREDOR) AS COCREDOR, TRIM(o.NUPROCESSO) AS PROCESSO,
       o.VADOCUMENTO AS VALOR, TRIM(o.NUPP) AS NUPP
FROM {SCHEMA}ORDEMBANCARIA o
WHERE EXISTS (SELECT 1 FROM {SCHEMA}NFEVINCULADA n
               WHERE n.COUG = o.COUG AND n.COGESTAO = o.COGESTAO AND n.NUDOCVINCULO = o.NUOB)
"""

# PP = Previsão de Pagamento (cabeçalho com data, credor, valor e indicador de cancelamento)
SQL_PP = f"""
SELECT p.COUG, p.COGESTAO, TRIM(p.NUPP) AS NUDOC, p.DAEMISSAO AS DATA_DOC,
       p.INTIPOCREDOR, TRIM(p.COCREDOR) AS COCREDOR, TRIM(p.NUPROCESSO) AS PROCESSO,
       p.VADOCUMENTO AS VALOR, p.INCANCELADA AS CANCELADO
FROM {SCHEMA}PREVISAOPAGTO p
JOIN (SELECT DISTINCT COUG, COGESTAO, NUDOCVINCULO FROM {SCHEMA}NFEVINCULADA) n
  ON n.COUG = p.COUG AND n.COGESTAO = p.COGESTAO AND n.NUDOCVINCULO = p.NUPP
"""

# OBs que foram canceladas (OBCANCELADA.NUDOCREF aponta para a OB original)
SQL_OB_CANCELADAS = f"""
SELECT DISTINCT c.COUG, c.COGESTAO, TRIM(c.NUDOCREF) AS NUDOC
FROM {SCHEMA}OBCANCELADA c
JOIN (SELECT DISTINCT COUG, COGESTAO, NUDOCVINCULO FROM {SCHEMA}NFEVINCULADA) n
  ON n.COUG = c.COUG AND n.COGESTAO = c.COGESTAO AND n.NUDOCVINCULO = c.NUDOCREF
"""

SQL_OC = f"""
SELECT c.COUG, c.COGESTAO, TRIM(c.NUOC) AS NUDOC, c.DAEMISSAO AS DATA_DOC,
       c.INTIPOCREDOR, TRIM(c.COCREDOR) AS COCREDOR, TRIM(c.NUPROCESSO) AS PROCESSO,
       c.VADOCUMENTO AS VALOR
FROM {SCHEMA}OBCANCELADA c
WHERE EXISTS (SELECT 1 FROM {SCHEMA}NFEVINCULADA n
               WHERE n.COUG = c.COUG AND n.COGESTAO = c.COGESTAO AND n.NUDOCVINCULO = c.NUOC)
"""

SQL_OP = f"""
SELECT p.COUG, p.COGESTAO, TRIM(p.NUOP) AS NUDOC,
       MAX(CASE WHEN p.NULINHA = 1 THEN p.VALANCAMENTO END) AS VALOR
FROM {SCHEMA}OPEVENTO p
WHERE EXISTS (SELECT 1 FROM {SCHEMA}NFEVINCULADA n
               WHERE n.COUG = p.COUG AND n.COGESTAO = p.COGESTAO AND n.NUDOCVINCULO = p.NUOP)
GROUP BY p.COUG, p.COGESTAO, p.NUOP
"""

SQL_CREDOR = f"SELECT TRIM(COCREDOR) AS COCREDOR, MIN(TRIM(NOCREDOR)) AS NOCREDOR FROM {SCHEMA}CREDOR GROUP BY TRIM(COCREDOR)"
SQL_GESTAO = f"SELECT COGESTAO, NOGESTAO FROM {SCHEMA}GESTAO"
SQL_UG = f"SELECT COUG, NOUG FROM {SCHEMA}UNIDADEGESTORA WHERE COUG <> 0 AND NOUG NOT LIKE '%TESTE%'"

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>NF-e Vinculadas — Controle de Notas Fiscais</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --navy:#0d1b3e;--navy-mid:#162550;--navy-light:#1e3267;
  --teal:#0090a8;--teal-light:#00b8d4;
  --surface:#fff;--bg:#f2f5f9;--border:#dce3ed;
  --row-alt:#f7f9fc;--hover:#eaf4f7;
  --text:#1a2033;--muted:#6b7a99;
  --red:#c0392b;--green:#1a7a44;--radius:10px;
  --shadow:0 2px 12px rgba(13,27,62,.10);
}
body{font-family:'Segoe UI',system-ui,Arial,sans-serif;background:var(--bg);color:var(--text);font-size:13px;min-height:100vh}
header{background:linear-gradient(135deg,var(--navy) 0%,var(--navy-light) 100%);color:#fff;padding:0 28px;height:58px;display:flex;align-items:center;justify-content:space-between;box-shadow:0 3px 16px rgba(13,27,62,.35);position:sticky;top:0;z-index:100}
.hlogo{width:32px;height:32px;background:var(--teal);border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:16px;flex-shrink:0;margin-right:14px}
header h1{font-size:14px;font-weight:700;letter-spacing:.6px;text-transform:uppercase}
header h1 span{font-weight:400;color:#9ab0cc;font-size:12px;display:block;text-transform:none;letter-spacing:0;margin-top:1px}
#ts{font-size:11px;color:#7a99bb;white-space:nowrap}
.voltar{font-size:11px;color:#7a99bb;text-decoration:none;display:flex;align-items:center;gap:4px;margin-left:20px;opacity:.8}
.voltar:hover{opacity:1}
.aviso{background:#fff8e6;border-bottom:1px solid #f0c060;padding:8px 28px;font-size:11.5px;color:#7a5c00;display:flex;align-items:flex-start;gap:8px;line-height:1.5}
.aviso details{flex:1}
.aviso summary{cursor:pointer;font-weight:600}
.aviso ul{margin:6px 0 2px 18px}
.aviso li{margin-bottom:4px}
.aviso code{background:#fff;padding:1px 5px;border-radius:4px;font-size:10.5px}
.fbar{background:var(--surface);border-bottom:1px solid var(--border);padding:14px 28px;display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.fg{display:flex;flex-direction:column;gap:4px}
.fg label{font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.6px}
.fg select{border:1.5px solid var(--border);border-radius:6px;padding:7px 28px 7px 10px;font-size:12.5px;min-width:130px;background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath fill='%236b7a99' d='M0 0l5 6 5-6z'/%3E%3C/svg%3E") no-repeat right 9px center;color:var(--text);cursor:pointer;appearance:none}
.fg select:focus{outline:none;border-color:var(--teal);box-shadow:0 0 0 3px rgba(0,144,168,.12)}
.ac-wrap{position:relative;min-width:200px}
.ac-input{border:1.5px solid var(--border);border-radius:6px;padding:7px 32px 7px 10px;font-size:12.5px;width:100%;background:#fff;color:var(--text);transition:border-color .15s}
.ac-input:focus{outline:none;border-color:var(--teal);box-shadow:0 0 0 3px rgba(0,144,168,.12)}
.ac-clear{position:absolute;right:8px;top:50%;transform:translateY(-50%);background:none;border:none;cursor:pointer;color:var(--muted);font-size:14px;display:none}
.ac-dd{position:absolute;top:calc(100% + 4px);left:0;right:0;background:#fff;border:1.5px solid var(--teal);border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.12);z-index:200;max-height:240px;overflow-y:auto;display:none}
.ac-dd-item{padding:8px 12px;cursor:pointer;font-size:12.5px;border-bottom:1px solid var(--border)}
.ac-dd-item:last-child{border-bottom:none}
.ac-dd-item:hover{background:var(--hover)}
.ac-dd-item strong{color:var(--navy);font-weight:700}
.ac-dd-empty{padding:12px;color:var(--muted);font-size:12px;text-align:center}
.btns{display:flex;gap:8px;flex-wrap:wrap;margin-left:auto}
.btn{border:none;border-radius:6px;padding:8px 16px;font-size:12px;font-weight:600;cursor:pointer;display:flex;align-items:center;gap:5px;transition:opacity .15s;white-space:nowrap}
.btn:hover{opacity:.85}
.btn-p{background:var(--teal);color:#fff}
.btn-g{background:var(--border);color:var(--text)}
.kpi-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;padding:18px 28px 4px}
.kpi{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:14px 18px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.kpi::before{content:'';position:absolute;top:0;left:0;right:0;height:3px;background:linear-gradient(90deg,var(--teal),var(--teal-light))}
.kpi.kw::before{background:linear-gradient(90deg,#f0a500,#ffcc44)}
.kpi.ka::before{background:linear-gradient(90deg,var(--red),#e74c3c)}
.kpi.ko::before{background:linear-gradient(90deg,var(--green),#27ae60)}
.kl{font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;margin-bottom:6px}
.kv{font-size:18px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1}
.ks{font-size:10.5px;color:var(--muted);margin-top:5px}
.badge{display:inline-block;border-radius:10px;padding:1px 8px;font-size:10px;font-weight:700;margin-right:4px;white-space:nowrap}
.br{background:#fde8e6;color:var(--red)}.bg{background:#e8f5ee;color:var(--green)}.bw{background:#fff3d6;color:#8a5a00}.bm{background:#eaeef5;color:var(--muted)}
.cnt-bar{padding:8px 28px;font-size:12px;color:var(--muted);margin-top:14px;background:var(--surface);border-top:1px solid var(--border);border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.sw{position:relative}
.sw input{border:2px solid var(--teal);border-radius:6px;padding:6px 12px 6px 32px;font-size:12.5px;width:340px;background:#fff}
.sw input:focus{outline:none;border-color:var(--navy)}
.sw input::placeholder{color:var(--teal);font-weight:500}
.sw::before{content:'🔍';position:absolute;left:9px;top:50%;transform:translateY(-50%);font-size:12px;pointer-events:none}
.tw{border-radius:var(--radius);border:1px solid var(--border);overflow:hidden;box-shadow:var(--shadow);overflow-x:auto;margin:18px 28px 6px}
table{width:100%;border-collapse:collapse;table-layout:fixed;min-width:1680px}
thead th{background:var(--navy);color:#c8d8ec;padding:11px 14px;font-size:11px;font-weight:600;text-align:left;white-space:nowrap;user-select:none;letter-spacing:.3px;overflow:hidden;text-overflow:ellipsis}
thead th.r{text-align:right}
td{padding:8px 14px;border-bottom:1px solid var(--border);font-size:12.5px;font-variant-numeric:tabular-nums;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
td.r{text-align:right}
tr.row-gestao{background:#1e3267;cursor:pointer}
tr.row-gestao:hover{background:#162550}
tr.row-gestao td{color:#e8f0fc;font-weight:700;padding:10px 14px;font-size:12px;border-bottom:2px solid #0d1b3e}
tr.row-ug{background:#2a4a7f;cursor:pointer}
tr.row-ug:hover{background:#243f6e}
tr.row-ug td{color:#dce8f8;font-weight:700;padding:9px 14px;font-size:12px;border-bottom:1.5px solid #1e3267}
tr.row-ug td:first-child{padding-left:26px}
tr.row-doc,tr.row-nfe,tr.row-lista{background:var(--surface)}
tr.row-doc:nth-child(even),tr.row-nfe:nth-child(even),tr.row-lista:nth-child(even){background:var(--row-alt)}
tr.row-doc:hover,tr.row-nfe:hover,tr.row-lista:hover{background:var(--hover)}
tr.row-doc td:first-child,tr.row-nfe td:first-child{padding-left:42px;font-weight:600}
tr.row-doc.sub td:first-child,tr.row-nfe.sub td:first-child{padding-left:58px;font-weight:400}
tr.row-nfe.sub,tr.row-doc.sub{background:#fbfcfe}
tr.row-doc[data-id],tr.row-nfe[data-id]{cursor:pointer}
td.mono,.mono{font-family:'Consolas','Courier New',monospace;font-size:12px}
.sm{font-size:10px;opacity:.6;font-weight:400}
.ciclo tr.row-nfe{background:#eef3fa}.ciclo tr.row-nfe:hover{background:var(--hover)}
.ciclo tr.row-nfe td:first-child{padding-left:14px}.ciclo tr.row-doc.sub td:first-child{padding-left:40px}
.tog{display:inline-block;width:16px;text-align:center;font-size:10px;opacity:.7}
tfoot td{background:#f0f4fb;font-weight:700;border-top:2px solid var(--teal);padding:10px 14px;font-size:12.5px;white-space:normal}
.empty{text-align:center;color:var(--muted);padding:40px}
.pag{display:flex;justify-content:space-between;align-items:center;margin:6px 28px 28px;font-size:12px;color:var(--muted)}
.pbtns{display:flex;gap:4px}
.pbtns button{min-width:30px;height:30px;border:1.5px solid var(--border);border-radius:6px;background:var(--surface);cursor:pointer;font-size:12px;font-weight:600;padding:0 8px;transition:all .12s}
.pbtns button:hover:not(:disabled):not(.active){border-color:var(--teal);color:var(--teal)}
.pbtns button.active{background:var(--teal);border-color:var(--teal);color:#fff}
.pbtns button:disabled{opacity:.35;cursor:default}
</style>
</head>
<body>
<header>
  <div style="display:flex;align-items:center">
    <div class="hlogo">🧾</div>
    <h1>NF-e Vinculadas
      <span>SIGGO · Notas fiscais eletrônicas vinculadas a NL, PP, OB, OC e OP</span>
    </h1>
    <a class="voltar" href="index.html">← Painel inicial</a>
  </div>
  <span id="ts">Gerado em: __TIMESTAMP__</span>
</header>

<div class="aviso">
  <span>ℹ️</span>
  <details>
    <summary>Como ler este painel — escopo, valores, agrupamentos, alertas e limites</summary>
    <ul>
      <li><strong>Escopo:</strong> todas as chaves de acesso de NF-e registradas no SIGGO (tabela <code>NFEVINCULADA</code>) e vinculadas a um documento: NL (liquidação), PP (previsão de pagamento), OB (ordem bancária), OC (OB cancelada) ou OP (ordem de pagamento). Cada linha de dados é um vínculo <em>nota × documento</em>; a mesma nota pode aparecer na NL, na PP e na OB.</li>
      <li><strong>Agrupamentos:</strong> <em>NF-e / Documento (ciclo de vida)</em> mostra cada nota e, ao expandir, todos os documentos ligados a ela em ordem cronológica, com a Gestão e a UG de cada um (por exemplo NL → PP → OP, ou NL → OB → OC). <em>Gestão / UG / NF-e</em> e <em>Gestão / UG / Documento</em> agrupam pela unidade que emitiu. A <em>Lista</em> mostra os vínculos sem agrupamento. Um documento é identificado por <strong>número + UG emitente</strong>. A <strong>ordem</strong> é pela data do documento (a NF-e é ordenada pelo primeiro documento do ciclo), da mais recente para a mais antiga ou o inverso.</li>
      <li><strong>Chave de acesso:</strong> a NF-e tem 44 dígitos. É <em>válida</em> quando tem só números, dígito verificador correto e modelo 55. <em>NFS-e (chave truncada)</em>: chave da NFS-e do padrão nacional, que tem 50 dígitos, gravada com apenas 44 (o campo do SIGGO é menor); o CNPJ do emitente, a nota e o mês de emissão ainda podem ser lidos, mas o final da chave se perdeu. <em>Identificador curto</em>: valor de 9 caracteres hexadecimais (ex.: 2FD3DBF4A), sem formato de NF-e ou NFS-e, concentrado em poucas UGs; deve ser verificado com a UG ou com a TI. <em>Outro modelo</em>: chave com dígito correto e modelo diferente de 55. <em>Dígito verificador inválido</em> e <em>Chave inválida</em>: erro de digitação ou texto livre.</li>
      <li><strong>Emitente:</strong> o CNPJ e a UF vêm da própria chave de acesso. O nome vem do cadastro de credores do SIGGO (<code>CREDOR</code>); quando só existe outro estabelecimento do mesmo CNPJ raiz, o nome aparece precedido de “≈”. Emitente sem cadastro de credor aparece só com CNPJ e UF.</li>
      <li><strong>Credor:</strong> na NL de órgãos da administração direta o credor costuma ser a UG pagadora (por exemplo <code>130101-00001</code>, o Tesouro), e não o fornecedor; o fornecedor aparece como credor na PP, na OP ou na OB do mesmo ciclo. Por isso o alerta <em>Emitente ≠ credor</em> compara o emitente com os credores de <strong>todos</strong> os documentos da NF-e e só dispara quando nenhum deles tem o mesmo CNPJ raiz.</li>
      <li><strong>Proteção de dados pessoais (LGPD):</strong> CPFs aparecem mascarados (***.123.456-**) e o nome de pessoa física, de empresário individual/MEI ou de credor identificado por CPF aparece só com as iniciais; nesses casos o CNPJ também é parcialmente ocultado, inclusive dentro da chave de acesso. A identificação é feita por regra automática (nome sem termo empresarial); casos que escapem devem ser comunicados.</li>
      <li><strong>Valor do documento:</strong> NL = valor da linha 1 dos eventos; PP e OB = valor do documento. É o valor do documento, <strong>não o da nota</strong>: um documento com várias notas repete o mesmo valor em cada uma. Nas linhas de Gestão, UG e NF-e os valores são somados <strong>por tipo</strong>, contando cada documento uma só vez. Não some NL com PP/OB: o mesmo gasto passa pelos três.</li>
      <li><strong>Alertas:</strong> <em>PP/OB cancelada</em> (PP com indicador de cancelamento ou OB com registro em <code>OBCANCELADA</code>); <em>Em n NLs</em> (mesma chave em mais de uma NL); <em>Emitente ≠ credor</em> (nenhum documento da nota tem credor com o mesmo CNPJ raiz do emitente); <em>NFS-e (chave truncada)</em>, <em>Identificador curto</em>, <em>Outro modelo</em> e <em>Chave inválida</em>; <em>NFS-e em ambiente de homologação</em> (nota de teste, sem valor fiscal).</li>
      <li><strong>Limites:</strong> o SIGGO não informa se a nota foi cancelada ou denegada na SEFAZ — o cancelamento exibido é o do documento no SIGGO. Só uma parte das liquidações tem NF-e vinculada (a vinculação é recente e nem todo evento a exige), portanto os totais retratam as notas vinculadas, não toda a despesa.</li>
    </ul>
  </details>
</div>

<div class="fbar">
  <div class="fg">
    <label>Gestão</label>
    <div class="ac-wrap">
      <input id="fg-input" class="ac-input" type="text" placeholder="Código ou nome…" autocomplete="off"
             oninput="onACInput('g')" onfocus="onACFocus('g')" onblur="onACBlur('g')">
      <button class="ac-clear" id="fg-clear" onclick="limparAC('g')" title="Limpar">✕</button>
      <div class="ac-dd" id="fg-dd"></div>
    </div>
  </div>
  <div class="fg">
    <label>Unidade Gestora</label>
    <div class="ac-wrap" style="min-width:280px">
      <input id="fu-input" class="ac-input" type="text" placeholder="Código ou nome…" autocomplete="off"
             oninput="onACInput('u')" onfocus="onACFocus('u')" onblur="onACBlur('u')">
      <button class="ac-clear" id="fu-clear" onclick="limparAC('u')" title="Limpar">✕</button>
      <div class="ac-dd" id="fu-dd"></div>
    </div>
  </div>
  <div class="fg"><label>Exercício</label><select id="f-ex" onchange="aplicar()"><option value="">Todos</option></select></div>
  <div class="fg"><label>Mês</label>
    <select id="f-mes" onchange="aplicar()">
      <option value="">Todos</option>
      <option value="1">1 - Janeiro</option><option value="2">2 - Fevereiro</option><option value="3">3 - Março</option>
      <option value="4">4 - Abril</option><option value="5">5 - Maio</option><option value="6">6 - Junho</option>
      <option value="7">7 - Julho</option><option value="8">8 - Agosto</option><option value="9">9 - Setembro</option>
      <option value="10">10 - Outubro</option><option value="11">11 - Novembro</option><option value="12">12 - Dezembro</option>
    </select></div>
  <div class="fg"><label>Tipo de documento</label><select id="f-tipo" onchange="aplicar()"><option value="">Todos</option></select></div>
  <div class="fg"><label>Situação da chave / alertas</label>
    <select id="f-sit" onchange="aplicar()">
      <option value="">Todas</option>
      <option value="valida">Chave válida (NF-e)</option>
      <option value="nfse">NFS-e (chave de 50 dígitos truncada)</option>
      <option value="curta">Identificador curto (9 caracteres)</option>
      <option value="dv">Dígito verificador inválido</option>
      <option value="invalida">Chave inválida (texto livre/em branco)</option>
      <option value="outro">Outro modelo de documento fiscal</option>
      <option value="homol">NFS-e em ambiente de homologação</option>
      <option value="repetida">Nota em mais de uma NL</option>
      <option value="credor">Emitente diferente do credor</option>
      <option value="cancelado">Documento cancelado (PP/OB)</option>
      <option value="alerta">Qualquer alerta</option>
    </select></div>
  <div class="fg"><label>Agrupar por</label>
    <select id="f-modo" onchange="trocarModo()">
      <option value="ciclo">NF-e / Documento (ciclo de vida)</option>
      <option value="nfe">Gestão / UG / NF-e</option>
      <option value="doc">Gestão / UG / Documento</option>
      <option value="lista">Lista (sem agrupamento)</option>
    </select></div>
  <div class="fg"><label>Ordenar por data</label>
    <select id="f-ord" onchange="trocarOrdem()">
      <option value="desc">Mais recente primeiro</option>
      <option value="asc">Mais antiga primeiro</option>
    </select></div>
  <div class="btns">
    <button class="btn btn-g" id="b-exp" onclick="expandirTudo()">▼ Expandir tudo</button>
    <button class="btn btn-g" id="b-rec" onclick="recolherTudo()">▲ Recolher tudo</button>
    <button class="btn btn-g" onclick="limpar()">↺ Limpar filtros</button>
    <button class="btn btn-p" onclick="exportar()">↓ Exportar CSV</button>
  </div>
</div>

<div class="kpi-row" id="krow"></div>
<div class="cnt-bar"><span id="cnt"></span>
  <div class="sw"><input id="busca" type="text" placeholder="Buscar por chave, documento, credor, CNPJ ou emitente…" oninput="aplicar()"></div>
</div>

<div class="tw">
  <table>
    <thead id="thead"></thead>
    <tbody id="tbody"></tbody>
    <tfoot id="tfoot"></tfoot>
  </table>
</div>
<div class="pag"><span id="pinfo"></span><div class="pbtns" id="pbtns"></div></div>

<script>
const DADOS=__DADOS__;
const ALL=DADOS.rows, UGS=DADOS.ug, GESTOES=DADOS.gestao, EMITS=DADOS.emit;
const MESES=['Janeiro','Fevereiro','Março','Abril','Maio','Junho','Julho','Agosto','Setembro','Outubro','Novembro','Dezembro'];
const POR_PAG=100;
let fil=[],pag=1,modo='ciclo',NODES={},contId=0,ordemDesc=true,grupos=[],pagC=1;
const POR_GRP=100;
const acState={g:{sel:'',list:[],inp:'fg-input',clr:'fg-clear',dd:'fg-dd'},u:{sel:'',list:[],inp:'fu-input',clr:'fu-clear',dd:'fu-dd'}};

const brl=v=>(v===null||v===undefined||isNaN(v))?'—':Number(v).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
const brlc=v=>{v=v||0;const a=Math.abs(v);return a>=1e9?'R$ '+(v/1e9).toLocaleString('pt-BR',{maximumFractionDigits:2})+' bi':a>=1e6?'R$ '+(v/1e6).toLocaleString('pt-BR',{maximumFractionDigits:1})+' mi':brl(v);};
const n=v=>Number(v).toLocaleString('pt-BR');
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const fmtCnpj=c=>c&&c.length===14?c.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/,'$1.$2.$3/$4-$5'):(c||'');
const docKey=r=>r.COUG+'|'+r.GC+'|'+r.DOC;
const ORDEM_TIPO=['NL','PP','OB','OC','OP'];
const ORDEM_CICLO=['NL','PP','OP','OB','OC'];

// Campos derivados (nomes vêm de dicionários para reduzir o tamanho do arquivo)
const CHAVE_OK=s=>s==='valida'||s==='outro'||s==='nfse';
ALL.forEach(r=>{
  r.UG=UGS[r.COUG]||r.COUG;
  r.GESTAO=GESTOES[r.GC]||r.GC;
  const e=EMITS[r.EM];
  r.EMIT_ID=e?e.i:'';r.EMIT=e?e.n:'';r.EMIT_APROX=e?!!e.a:false;
  r.EMIT_LBL=!CHAVE_OK(r.SIT)?'—':[r.EMIT_ID,(r.EMIT?(r.EMIT_APROX?'≈ ':'')+r.EMIT:'(sem cadastro de credor)'),r.UF_EMIT].join(' · ');
  r.MES_LBL=r.MES?r.MES+' - '+MESES[r.MES-1]:'';
  r.DT=r.DATA?+(r.DATA.slice(6)+r.DATA.slice(3,5)+r.DATA.slice(0,2)):0;
  r.HOMOL=r.SIT==='nfse'&&r.CHAVE.charAt(7)==='2';
});

function somaTipo(rows){
  const seen=new Set(),t={};
  rows.forEach(r=>{const k=docKey(r);if(seen.has(k))return;seen.add(k);t[r.TIPO]=(t[r.TIPO]||0)+(r.VALOR||0);});
  return t;
}
function aggTxt(rows){
  const t=somaTipo(rows);
  const p=ORDEM_TIPO.filter(x=>t[x]!==undefined).map(x=>`<span style="opacity:.75">${x}</span> ${brlc(t[x])}`);
  return p.join(' · ')||'—';
}
function alertasRows(rows){
  const f={inv:0,curta:0,dv:0,outro:0,nfse:0,hom:0,rep:0,cd:0,canc:0};let nl=0,tp='';
  rows.forEach(r=>{if(r.SIT==='invalida')f.inv++;if(r.SIT==='curta')f.curta++;if(r.SIT==='dv')f.dv++;if(r.SIT==='outro')f.outro++;if(r.SIT==='nfse')f.nfse++;if(r.HOMOL)f.hom++;if(r.REPETIDA){f.rep++;nl=Math.max(nl,r.N_NL);}if(r.CREDOR_DIF)f.cd++;if(r.CANCELADO){f.canc++;tp=r.TIPO;}});
  let h='';
  if(f.canc)h+=`<span class="badge br" title="Documento cancelado no SIGGO">${tp} cancelada</span>`;
  if(f.curta)h+='<span class="badge bw" title="Valor de 9 caracteres: não tem formato de NF-e">Identificador curto</span>';
  if(f.dv)h+='<span class="badge br" title="44 dígitos, mas o dígito verificador não confere">DV inválido</span>';
  if(f.inv)h+='<span class="badge br">Chave inválida</span>';
  if(f.outro)h+='<span class="badge bw" title="Chave de 44 dígitos com modelo diferente de 55">Outro modelo</span>';
  if(f.nfse)h+='<span class="badge bw" title="Chave de NFS-e (padrão nacional, 50 dígitos) gravada com 44: os últimos dígitos se perderam">NFS-e (chave truncada)</span>';
  if(f.hom)h+='<span class="badge br" title="O ambiente da chave é de homologação (teste): a nota não tem valor fiscal">NFS-e em homologação</span>';
  if(f.rep)h+=`<span class="badge bw" title="A mesma chave aparece em ${nl} NLs diferentes">Em ${nl} NLs</span>`;
  if(f.cd)h+='<span class="badge bw" title="Nenhum documento da nota tem credor com o mesmo CNPJ raiz do emitente">Emitente ≠ credor</span>';
  return h||'<span class="badge bg">OK</span>';
}
const labelEmit=rows=>{
  const m=new Map();rows.forEach(r=>{if(CHAVE_OK(r.SIT))m.set(r.EM,r.EMIT_LBL);});
  if(m.size===0)return '—';if(m.size===1)return [...m.values()][0];return m.size+' emitentes';
};
const chaveLbl=r=>r.CHAVE.trim()||'(em branco)';

/* ── Autocomplete (Gestão / UG) ── */
function prepararListas(){
  const g={},u={};
  ALL.forEach(r=>{g[r.GC]=r.GESTAO;u[r.COUG]=r.UG;});
  const f=o=>Object.entries(o).map(([c,label])=>({c,label})).sort((a,b)=>a.c.localeCompare(b.c,'pt-BR'));
  acState.g.list=f(g);acState.u.list=f(u);
}
function onACInput(k){
  const st=acState[k],v=document.getElementById(st.inp).value.toLowerCase();
  renderACDD(k,v?st.list.filter(x=>x.c.includes(v)||x.label.toLowerCase().includes(v)):st.list);
  if(!v){st.sel='';document.getElementById(st.clr).style.display='none';aplicar();}
}
function onACFocus(k){const st=acState[k],v=document.getElementById(st.inp).value.toLowerCase();renderACDD(k,v?st.list.filter(x=>x.c.includes(v)||x.label.toLowerCase().includes(v)):st.list);}
function onACBlur(k){setTimeout(()=>document.getElementById(acState[k].dd).style.display='none',200);}
function renderACDD(k,lista){
  const dd=document.getElementById(acState[k].dd);
  if(!lista.length){dd.innerHTML='<div class="ac-dd-empty">Nenhum resultado</div>';dd.style.display='block';return;}
  dd.innerHTML=lista.slice(0,100).map(x=>{
    const sep=x.label.indexOf(' · ');
    const h=sep>=0?'<strong>'+esc(x.label.slice(0,sep))+'</strong> · '+esc(x.label.slice(sep+3)):esc(x.label);
    return '<div class="ac-dd-item" data-k="'+k+'" data-c="'+esc(x.c)+'">'+h+'</div>';
  }).join('');
  dd.querySelectorAll('.ac-dd-item').forEach(el=>el.addEventListener('mousedown',()=>{
    const it=acState[el.dataset.k].list.find(x=>x.c===el.dataset.c);selAC(el.dataset.k,it.c,it.label);}));
  dd.style.display='block';
}
function selAC(k,c,label){const st=acState[k];st.sel=c;document.getElementById(st.inp).value=label;document.getElementById(st.dd).style.display='none';document.getElementById(st.clr).style.display='block';aplicar();}
function limparAC(k,semAplicar){const st=acState[k];st.sel='';document.getElementById(st.inp).value='';document.getElementById(st.clr).style.display='none';document.getElementById(st.dd).style.display='none';if(!semAplicar)aplicar();}

/* ── Filtros ── */
function aplicar(){
  const ex=document.getElementById('f-ex').value,mes=document.getElementById('f-mes').value,tipo=document.getElementById('f-tipo').value,sit=document.getElementById('f-sit').value;
  const b=document.getElementById('busca').value.trim().toLowerCase();
  fil=ALL.filter(r=>{
    if(acState.g.sel&&r.GC!==acState.g.sel)return false;
    if(acState.u.sel&&r.COUG!==acState.u.sel)return false;
    if(ex&&r.EX!==ex)return false;
    if(mes&&String(r.MES)!==mes)return false;
    if(tipo&&r.TIPO!==tipo)return false;
    if(['valida','nfse','curta','dv','invalida','outro'].includes(sit)&&r.SIT!==sit)return false;
    if(sit==='homol'&&!r.HOMOL)return false;
    if(sit==='repetida'&&!r.REPETIDA)return false;
    if(sit==='credor'&&!r.CREDOR_DIF)return false;
    if(sit==='cancelado'&&!r.CANCELADO)return false;
    if(sit==='alerta'&&r.SIT==='valida'&&!r.REPETIDA&&!r.CREDOR_DIF&&!r.CANCELADO)return false;
    if(b&&!(r.CHAVE+' '+r.DOC+' '+r.CREDOR+' '+r.EMIT_ID+' '+r.EMIT+' '+r.UG).toLowerCase().includes(b))return false;
    return true;
  });
  fil.sort((a,b)=>cmpDT(a.DT,b.DT));
  pag=1;render();kpis();
}
function limpar(){
  document.getElementById('busca').value='';
  ['f-ex','f-mes','f-tipo','f-sit'].forEach(i=>document.getElementById(i).value='');
  limparAC('g',true);limparAC('u',true);aplicar();
}
function trocarModo(){modo=document.getElementById('f-modo').value;render();}
function trocarOrdem(){ordemDesc=document.getElementById('f-ord').value==='desc';aplicar();}
const cmpDT=(a,b)=>{if(!a&&!b)return 0;if(!a)return 1;if(!b)return -1;return ordemDesc?b-a:a-b;};
const minDT=rows=>rows.reduce((m,r)=>r.DT&&(!m||r.DT<m)?r.DT:m,0);

/* ── Render ── */
const TH_ARV='<tr><th style="width:350px">Gestão / UG / __ITEM__</th><th style="width:230px">Credor</th><th style="width:320px">Emitente (CNPJ · nome · UF)</th><th style="width:190px">Alertas</th><th style="width:95px">Data</th><th style="width:210px">Documento</th><th class="r" style="width:285px">Valor do documento</th></tr>';
const TH_CICLO='<tr><th style="width:330px">NF-e / Documento</th><th style="width:250px">Gestão · UG</th><th style="width:230px">Credor</th><th style="width:290px">Emitente (CNPJ · nome · UF)</th><th style="width:210px">Alertas</th><th style="width:100px">Data</th><th style="width:200px">Documento</th><th class="r" style="width:250px">Valor do documento</th></tr>';
const TH_LISTA='<tr><th style="width:230px">Unidade Gestora</th><th style="width:220px">Credor</th><th style="width:330px">Chave de acesso</th><th style="width:310px">Emitente (CNPJ · nome · UF)</th><th style="width:190px">Alertas</th><th style="width:95px">Data</th><th style="width:210px">Documento</th><th class="r" style="width:150px">Valor do documento</th></tr>';
const DESC_TIPO={NL:'Liquidação',PP:'Previsão de pagamento',OB:'Ordem bancária',OC:'OB cancelada',OP:'Ordem de pagamento'};
const docCell=(r,comNum)=>`${comNum?esc(r.DOC)+' ':''}<span class="badge bm" title="${DESC_TIPO[r.TIPO]||''}">${r.TIPO}</span><span class="sm">${DESC_TIPO[r.TIPO]||''}</span>`;
const tiposCell=rows=>ORDEM_CICLO.filter(t=>rows.some(r=>r.TIPO===t)).map(t=>`<span class="badge bm" title="${DESC_TIPO[t]}">${t}</span>`).join('<span class="sm">→ </span>');
function nfeEmissao(r){
  const k=r.CHAVE;let aamm='';
  if(r.SIT==='valida')aamm=k.slice(2,6);else if(r.SIT==='nfse')aamm=k.slice(36,40);
  return /^\d{4}$/.test(aamm)&&+aamm.slice(2)>=1&&+aamm.slice(2)<=12?aamm.slice(2)+'/20'+aamm.slice(0,2):'';
}
function setLargura(px,ciclo){const tb=document.querySelector('.tw table');tb.style.minWidth=px+'px';tb.classList.toggle('ciclo',!!ciclo);}
function montaPag(tot,atual,fn){
  const bt=[],add=(l,p,dis,act)=>bt.push(`<button ${dis?'disabled':''} class="${act?'active':''}" onclick="${fn}(${p})">${l}</button>`);
  add('‹',atual-1,atual===1,false);
  const j=new Set([1,tot,atual-1,atual,atual+1].filter(x=>x>=1&&x<=tot));let ult=0;
  [...j].sort((a,b)=>a-b).forEach(p=>{if(ult&&p-ult>1)bt.push('<button disabled>…</button>');add(p,p,false,p===atual);ult=p;});
  add('›',atual+1,atual===tot,false);
  return bt.join('');
}
function totaisTxt(){const t=somaTipo(fil);return ORDEM_CICLO.filter(x=>t[x]!==undefined).map(x=>x+': '+brl(t[x])).join(' · ');}

function render(){
  document.getElementById('b-exp').style.display=document.getElementById('b-rec').style.display=(modo==='lista'||modo==='ciclo')?'none':'';
  if(!fil.length){
    document.getElementById('thead').innerHTML='';
    document.getElementById('tbody').innerHTML='<tr><td class="empty">Nenhum registro com os filtros selecionados.</td></tr>';
    document.getElementById('tfoot').innerHTML='';document.getElementById('pbtns').innerHTML='';document.getElementById('pinfo').textContent='';
    document.getElementById('cnt').textContent='Nenhum registro';return;
  }
  if(modo==='lista')renderLista();else if(modo==='ciclo')renderCiclo();else renderArvore();
}
function cntTxt(extra){
  const docs=new Set(fil.map(docKey)).size,nf=new Set(fil.map(r=>r.CHAVE)).size;
  document.getElementById('cnt').textContent=n(fil.length)+' vínculos nota × documento · '+n(docs)+' documentos · '+n(nf)+' chaves distintas'+(extra?' · '+extra:'');
}

/* Ciclo de vida: NF-e → documentos (NL → PP → OP/OB → OC) */
function renderCiclo(){
  setLargura(1800,true);
  document.getElementById('thead').innerHTML=TH_CICLO;
  const m=new Map();
  fil.forEach(r=>{const k=chaveLbl(r);let g=m.get(k);if(!g){g=[];m.set(k,g);}g.push(r);});
  grupos=[...m.values()].map(rows=>({rows,dt:minDT(rows)}));
  grupos.sort((a,b)=>cmpDT(a.dt,b.dt)||chaveLbl(a.rows[0]).localeCompare(chaveLbl(b.rows[0])));
  cntTxt('');pagC=1;desenhaCiclo();
}
function desenhaCiclo(){
  NODES={};contId=0;
  const tot=Math.ceil(grupos.length/POR_GRP);if(pagC>tot)pagC=tot;
  const ini=(pagC-1)*POR_GRP;
  document.getElementById('tbody').innerHTML=grupos.slice(ini,ini+POR_GRP).map(g=>linhaCiclo(g.rows)).join('');
  document.getElementById('tfoot').innerHTML=`<tr><td colspan="8">Total por tipo de documento (cada documento contado uma vez; não somar tipos diferentes) — ${totaisTxt()}</td></tr>`;
  document.getElementById('pinfo').textContent=`NF-e ${n(ini+1)}–${n(Math.min(ini+POR_GRP,grupos.length))} de ${n(grupos.length)}`;
  document.getElementById('pbtns').innerHTML=montaPag(tot,pagC,'irC');
}
function irC(p){pagC=p;desenhaCiclo();window.scrollTo({top:document.querySelector('.cnt-bar').offsetTop-70,behavior:'smooth'});}
function linhaCiclo(rows){
  const r=rows[0],id='c'+(++contId);
  const docs=new Map();rows.forEach(x=>{const k=docKey(x);if(!docs.has(k))docs.set(k,x);});
  const ord=[...docs.values()].sort((a,b)=>(a.DT||99999999)-(b.DT||99999999)||ORDEM_CICLO.indexOf(a.TIPO)-ORDEM_CICLO.indexOf(b.TIPO)||a.DOC.localeCompare(b.DOC));
  NODES[id]=()=>ord.map((x,i)=>`<tr class="row-doc sub" data-par="${id}"><td><span class="sm">${i+1}. ${DESC_TIPO[x.TIPO]||'Documento'}</span></td><td title="${esc(x.GESTAO+' / '+x.UG)}"><span class="sm">G${x.GC}</span> ${esc(x.UG)}</td><td title="${esc(x.CREDOR)}">${esc(x.CREDOR||'—')}</td><td></td><td>${alertasRows([x])}</td><td>${esc(x.DATA||'—')}</td><td>${docCell(x,true)}</td><td class="r">${brl(x.VALOR)}</td></tr>`).join('');
  const em=nfeEmissao(r);
  return `<tr class="row-nfe" data-id="${id}" data-l="1" onclick="tog('${id}')"><td class="mono" title="${esc(r.CHAVE)}"><span class="tog">▶</span> ${esc(chaveLbl(r))} <span class="sm">(${docs.size} doc${docs.size!==1?'s':''})</span></td><td></td><td></td><td title="${esc(labelEmit(rows))}">${esc(labelEmit(rows))}</td><td>${alertasRows(rows)}</td><td>${em?'<span class="sm">NF-e</span> '+em:'—'}</td><td>${tiposCell([...docs.values()])}</td><td class="r">${aggTxt(rows)}</td></tr>`;
}

/* Agrupamentos por Gestão / UG */
function renderArvore(){
  setLargura(1700,false);
  document.getElementById('thead').innerHTML=TH_ARV.replace('__ITEM__',modo==='doc'?'Documento / NF-e':'NF-e / Documento');
  document.getElementById('pbtns').innerHTML='';document.getElementById('pinfo').textContent='';
  NODES={};contId=0;
  const tree=new Map();
  fil.forEach(r=>{
    let g=tree.get(r.GC);if(!g){g={rows:[],ugs:new Map()};tree.set(r.GC,g);}
    g.rows.push(r);
    let u=g.ugs.get(r.COUG);if(!u){u={rows:[],itens:new Map()};g.ugs.set(r.COUG,u);}
    u.rows.push(r);
    const k=modo==='doc'?docKey(r):chaveLbl(r);
    let it=u.itens.get(k);if(!it){it=[];u.itens.set(k,it);}
    it.push(r);
  });
  cntTxt(tree.size+' Gestão/ões · '+new Set(fil.map(r=>r.COUG)).size+' UGs');
  let html='';
  [...tree.keys()].sort().forEach(gc=>{
    const g=tree.get(gc),id='g'+gc,nUg=g.ugs.size;
    const nDocs=new Set(g.rows.map(docKey)).size;
    NODES[id]=()=>[...g.ugs.keys()].sort((a,b)=>Number(a)-Number(b)).map(uc=>linhaUG(id,uc,g.ugs.get(uc))).join('');
    html+=`<tr class="row-gestao" data-id="${id}" data-l="1" onclick="tog('${id}')"><td><span class="tog">▶</span> GESTÃO ${esc(g.rows[0].GESTAO)} <span class="sm">(${nUg} UG${nUg!==1?'s':''} · ${n(nDocs)} doc${nDocs!==1?'s':''})</span></td><td></td><td></td><td></td><td></td><td></td><td class="r">${aggTxt(g.rows)}</td></tr>`;
  });
  document.getElementById('tbody').innerHTML=html;
  document.getElementById('tfoot').innerHTML=`<tr><td colspan="7">Total por tipo de documento (cada documento contado uma vez; não somar tipos diferentes) — ${totaisTxt()}</td></tr>`;
}
function linhaUG(par,uc,u){
  const id=par+'u'+uc,nDocs=new Set(u.rows.map(docKey)).size,nNf=new Set(u.rows.map(r=>r.CHAVE)).size;
  const rot=a=>modo==='doc'?a[0].DOC:chaveLbl(a[0]);
  NODES[id]=()=>[...u.itens.values()].sort((a,b)=>cmpDT(minDT(a),minDT(b))||rot(a).localeCompare(rot(b))).map(rows=>modo==='doc'?linhaDoc(id,rows):linhaNfe(id,rows)).join('');
  return `<tr class="row-ug" data-id="${id}" data-par="${par}" data-l="2" onclick="tog('${id}')"><td><span class="tog">▶</span> UG ${esc(u.rows[0].UG)} <span class="sm">(${n(nDocs)} doc${nDocs!==1?'s':''} · ${n(nNf)} NF-e)</span></td><td></td><td></td><td></td><td></td><td></td><td class="r">${aggTxt(u.rows)}</td></tr>`;
}
// Modo Documento: documento → NF-e
function linhaDoc(par,rows){
  const r=rows[0],id=par+'d'+(++contId);
  NODES[id]=()=>rows.map(x=>`<tr class="row-nfe sub" data-par="${id}"><td class="mono" title="${esc(x.CHAVE)}">${esc(chaveLbl(x))}</td><td></td><td title="${esc(x.EMIT_LBL)}">${esc(x.EMIT_LBL)}</td><td>${alertasRows([x])}</td><td></td><td></td><td></td></tr>`).join('');
  const nn=rows.length;
  return `<tr class="row-doc" data-id="${id}" data-par="${par}" data-l="3" onclick="tog('${id}')"><td><span class="tog">▶</span> ${esc(r.DOC)} <span class="badge bm">${r.TIPO}</span> <span class="sm">(${nn} NF-e)</span></td><td title="${esc(r.CREDOR)}">${esc(r.CREDOR||'—')}</td><td title="${esc(labelEmit(rows))}">${esc(labelEmit(rows))}</td><td>${alertasRows(rows)}</td><td>${esc(r.DATA||'—')}</td><td>${docCell(r,false)}</td><td class="r">${brl(r.VALOR)}</td></tr>`;
}
// Modo NF-e: NF-e → documentos correlatos
function linhaNfe(par,rows){
  const r=rows[0],id=par+'n'+(++contId);
  const docs=new Map();rows.forEach(x=>{const k=docKey(x);if(!docs.has(k))docs.set(k,[]);docs.get(k).push(x);});
  const ord=[...docs.values()].sort((a,b)=>(a[0].DT||99999999)-(b[0].DT||99999999)||ORDEM_CICLO.indexOf(a[0].TIPO)-ORDEM_CICLO.indexOf(b[0].TIPO)||a[0].DOC.localeCompare(b[0].DOC));
  NODES[id]=()=>ord.map(d=>{const x=d[0];return `<tr class="row-doc sub" data-par="${id}"><td><span class="sm">${DESC_TIPO[x.TIPO]||'Documento'}</span></td><td title="${esc(x.CREDOR)}">${esc(x.CREDOR||'—')}</td><td></td><td>${alertasRows([x])}</td><td>${esc(x.DATA||'—')}</td><td>${docCell(x,true)}</td><td class="r">${brl(x.VALOR)}</td></tr>`;}).join('');
  return `<tr class="row-nfe" data-id="${id}" data-par="${par}" data-l="3" onclick="tog('${id}')"><td class="mono" title="${esc(r.CHAVE)}"><span class="tog">▶</span> ${esc(chaveLbl(r))} <span class="sm">(${docs.size} doc${docs.size!==1?'s':''})</span></td><td></td><td title="${esc(r.EMIT_LBL)}">${esc(r.EMIT_LBL)}</td><td>${alertasRows(rows)}</td><td></td><td>${tiposCell([...docs.values()].map(d=>d[0]))}</td><td class="r">${aggTxt(rows)}</td></tr>`;
}
function tog(id){
  const tr=document.querySelector(`tr[data-id="${id}"]`),t=tr.querySelector('.tog');
  if(t.textContent==='▼'){removerDesc(id);t.textContent='▶';}
  else{tr.insertAdjacentHTML('afterend',NODES[id]());t.textContent='▼';}
}
function removerDesc(id){
  document.querySelectorAll(`tr[data-par="${id}"]`).forEach(r=>{if(r.dataset.id)removerDesc(r.dataset.id);r.remove();});
}
function expandirTudo(){
  const prof=fil.length<=1500?9:2;
  let again=true;
  while(again){again=false;document.querySelectorAll('tr[data-id]').forEach(tr=>{
    if(+tr.dataset.l<=prof&&tr.querySelector('.tog').textContent==='▶'){tog(tr.dataset.id);again=true;}});}
  if(prof===2)cntTxt('expandido até o nível de documento/NF-e; filtre para expandir tudo');
}
function recolherTudo(){
  document.querySelectorAll('tr[data-l="1"]').forEach(tr=>{removerDesc(tr.dataset.id);tr.querySelector('.tog').textContent='▶';});
}

function renderLista(){
  setLargura(1680,false);
  document.getElementById('thead').innerHTML=TH_LISTA;
  cntTxt('');
  const tot=Math.ceil(fil.length/POR_PAG);if(pag>tot)pag=tot;
  const ini=(pag-1)*POR_PAG,fatia=fil.slice(ini,ini+POR_PAG);
  document.getElementById('tbody').innerHTML=fatia.map(r=>`<tr class="row-lista">
    <td title="${esc(r.UG)}">${esc(r.UG)}</td>
    <td title="${esc(r.CREDOR)}">${esc(r.CREDOR||'—')}</td><td class="mono" title="${esc(r.CHAVE)}">${esc(chaveLbl(r))}</td>
    <td title="${esc(r.EMIT_LBL)}">${esc(r.EMIT_LBL)}</td><td>${alertasRows([r])}</td><td>${esc(r.DATA||'—')}</td><td>${docCell(r,true)}</td><td class="r">${brl(r.VALOR)}</td></tr>`).join('');
  document.getElementById('tfoot').innerHTML=`<tr><td colspan="8">Total por tipo de documento (cada documento contado uma vez; não somar tipos diferentes) — ${totaisTxt()}</td></tr>`;
  document.getElementById('pinfo').textContent=`Mostrando ${n(ini+1)}–${n(Math.min(ini+POR_PAG,fil.length))} de ${n(fil.length)}`;
  document.getElementById('pbtns').innerHTML=montaPag(tot,pag,'ir');
}
function ir(p){pag=p;renderLista();window.scrollTo({top:document.querySelector('.cnt-bar').offsetTop-70,behavior:'smooth'});}

/* ── KPIs ── */
function kpis(){
  if(!fil.length){document.getElementById('krow').innerHTML='';return;}
  const seen=new Set(),T={};
  fil.forEach(r=>{const k=docKey(r);if(seen.has(k))return;seen.add(k);
    const t=T[r.TIPO]||(T[r.TIPO]={n:0,v:0,nc:0,vc:0});
    if(r.CANCELADO&&r.TIPO!=='OC'){t.nc++;t.vc+=r.VALOR||0;}else{t.n++;t.v+=r.VALOR||0;}});
  const g=t=>T[t]||{n:0,v:0,nc:0,vc:0};
  const sub=t=>`${n(g(t).n)} documento${g(t).n!==1?'s':''}${g(t).nc?' · exclui '+n(g(t).nc)+' cancelado'+(g(t).nc!==1?'s':'')+' ('+brlc(g(t).vc)+')':''}`;
  document.getElementById('krow').innerHTML=`
    <div class="kpi"><div class="kl">Valor liquidado (NLs)</div><div class="kv">${brl(g('NL').v)}</div><div class="ks">${sub('NL')}</div></div>
    <div class="kpi"><div class="kl">Valor previsto para pagamento (PPs)</div><div class="kv">${brl(g('PP').v)}</div><div class="ks">${sub('PP')}</div></div>
    <div class="kpi"><div class="kl">Valor pago (OPs)</div><div class="kv">${brl(g('OP').v)}</div><div class="ks">${sub('OP')}</div></div>
    <div class="kpi"><div class="kl">Valor pago (OBs)</div><div class="kv">${brl(g('OB').v)}</div><div class="ks">${sub('OB')}</div></div>
    <div class="kpi ka"><div class="kl">Valor cancelado (OCs)</div><div class="kv" style="color:var(--red)">${brl(g('OC').v)}</div><div class="ks">${n(g('OC').n)} documento${g('OC').n!==1?'s':''} OC</div></div>`;
}

/* ── Exportação ── */
function exportar(){
  if(!fil.length)return alert('Nenhum dado para exportar.');
  const hdr=['Gestao','Cod UG','Unidade Gestora','Documento','Tipo','Data','Mes','Credor','Chave de acesso','CNPJ/CPF emitente','Nome emitente','UF emitente','Modelo','Valor do documento','Situacao da chave','Em varias NLs','Emitente diferente do credor','Documento cancelado'];
  const cel=v=>{if(typeof v==='number')return String(v).replace('.',',');const s=v??'';return /^\d{9,}$/.test(s)?`="${s}"`:String(s).replace(/;/g,',');};
  const linhas=[hdr.join(';'),...fil.map(r=>[r.GC,r.COUG,r.UG,r.DOC,r.TIPO,r.DATA,r.MES_LBL,r.CREDOR,r.CHAVE,r.EMIT_ID,r.EMIT,r.UF_EMIT,r.MODELO,r.VALOR,r.SIT,r.REPETIDA?'Sim':'Nao',r.CREDOR_DIF?'Sim':'Nao',r.CANCELADO?'Sim':'Nao'].map(cel).join(';'))];
  const a=Object.assign(document.createElement('a'),{href:URL.createObjectURL(new Blob(['﻿'+linhas.join('\n')],{type:'text/csv;charset=utf-8'})),download:'nfe_vinculadas.csv'});
  a.click();URL.revokeObjectURL(a.href);
}

/* ── Inicialização ── */
[...new Set(ALL.map(r=>r.EX).filter(Boolean))].sort().reverse().forEach(x=>document.getElementById('f-ex').insertAdjacentHTML('beforeend',`<option>${x}</option>`));
ORDEM_TIPO.filter(t=>ALL.some(r=>r.TIPO===t)).forEach(t=>document.getElementById('f-tipo').insertAdjacentHTML('beforeend',`<option>${t}</option>`));
prepararListas();
Object.assign(window,{onACInput,onACFocus,onACBlur,limparAC,aplicar,limpar,trocarModo,trocarOrdem,tog,expandirTudo,recolherTudo,exportar,ir,irC});
aplicar();
</script>
</body>
</html>"""


# ── Oracle ──────────────────────────────────────────────────────────────────────
oracledb.init_oracle_client(lib_dir=r"C:\oracle\instantclient_23_0")


def consulta(cur, sql: str, nome: str = "") -> pd.DataFrame:
    t0 = datetime.now()
    cur.execute(sql)
    cols = [c[0] for c in cur.description]
    df = pd.DataFrame(cur.fetchall(), columns=cols)
    print(f"[{datetime.now():%H:%M:%S}]   {nome}: {len(df):,} linhas em {(datetime.now() - t0).total_seconds():.1f}s", flush=True)
    return df


def dv_ok(chave: str) -> bool:
    s, p = 0, 2
    for d in reversed(chave[:43]):
        s += (ord(d) - 48) * p  # NF-e alfanumérica (NT 2026.004): valor = ASCII - 48; para dígitos é o próprio dígito
        p = 2 if p == 9 else p + 1
    r = s % 11
    return (0 if r < 2 else 11 - r) == ord(chave[43]) - 48


def extrair() -> pd.DataFrame:
    print(f"[{datetime.now():%H:%M:%S}] Conectando ao Oracle…")
    with oracledb.connect(user=ORACLE_USER, password=ORACLE_PASS, dsn=ORACLE_DSN) as conn:
        with conn.cursor() as cur:
            print(f"[{datetime.now():%H:%M:%S}] Lendo NFEVINCULADA e documentos…")
            nfe = consulta(cur, SQL_NFE, "NFEVINCULADA")
            nl = consulta(cur, SQL_NL, "NL")
            nl_valor = consulta(cur, SQL_NL_VALOR, "NL valor")
            ob = consulta(cur, SQL_OB, "OB")
            pp = consulta(cur, SQL_PP, "PP")
            ob_canc = consulta(cur, SQL_OB_CANCELADAS, "OB canceladas")
            oc = consulta(cur, SQL_OC, "OC")
            op = consulta(cur, SQL_OP, "OP")
            credor = consulta(cur, SQL_CREDOR, "CREDOR")
            ug = consulta(cur, SQL_UG, "UG")
            gestao = consulta(cur, SQL_GESTAO, "GESTAO")

    chaves = ["COUG", "COGESTAO", "NUDOC"]
    nl_ = nl.merge(nl_valor, on=chaves, how="left")
    ob_ = ob.drop(columns=["NUPP"])
    pp_ = pp.copy()
    oc_ = oc.copy()
    op_ = op.copy()
    docs = pd.concat([nl_, ob_, pp_, oc_, op_], ignore_index=True)
    docs = docs.drop_duplicates(subset=chaves)
    docs["CANCELADO"] = pd.to_numeric(docs["CANCELADO"], errors="coerce").fillna(0).astype(int)
    docs.loc[docs["NUDOC"].str[4:6] == "OC", "CANCELADO"] = 1
    ob_canc["OB_CANC"] = 1
    docs = docs.merge(ob_canc, on=chaves, how="left")
    docs.loc[docs["OB_CANC"] == 1, "CANCELADO"] = 1
    docs = docs.drop(columns=["OB_CANC"])

    df = nfe.merge(docs, on=chaves, how="left")
    df = df.merge(credor, on="COCREDOR", how="left")
    df = df.merge(ug, on="COUG", how="left")
    df = df.merge(gestao, on="COGESTAO", how="left")

    df["TIPO"] = df["NUDOC"].str[4:6]
    df["CHAVE"] = df["CHAVE"].astype(str).str.strip()

    # Data: data do documento; se não houver, data da última alteração do vínculo
    def data_vinculo(s):
        s = str(s or "")[:8]
        return pd.to_datetime(s, format="%Y%m%d", errors="coerce") if re.fullmatch(r"20\d{6}", s) else pd.NaT

    d_doc = pd.to_datetime(df["DATA_DOC"], errors="coerce")
    d_alt = df["ULTALTERACAO"].map(data_vinculo)
    df["DATA"] = d_doc.fillna(d_alt)

    # Classificação da chave
    #  valida  : NF-e (modelo 55, 44 dígitos, DV correto)
    #  nfse    : chave de NFS-e padrão nacional (50 dígitos) gravada truncada em 44
    #            (cMun 7 + tpAmb 1 + tpInsc 1 + CNPJ 14 + nNFSe 13 + AAMM 4 + ...)
    #  outro   : 44 dígitos com DV correto e modelo diferente de 55
    #  dv      : 44 dígitos com DV incorreto (e que não é NFS-e)
    #  curta   : 9 caracteres hexadecimais (não é NF-e)
    #  invalida: demais (texto livre, em branco)
    num = df["CHAVE"].str.fullmatch(r"[0-9A-Z]{44}")  # 44 posições; letras só no trecho do CNPJ alfanumérico (desde jul/2026)
    df["SIT"] = "invalida"
    df.loc[df["CHAVE"].str.fullmatch(r"[0-9A-Fa-f]{9}"), "SIT"] = "curta"
    df["MODELO"] = ""
    df["CNPJ_EMIT"] = ""
    df["UF_EMIT"] = ""
    for i in df.index[num]:
        k = df.at[i, "CHAVE"]
        if dv_ok(k) and k[20:22] == "55":
            df.at[i, "SIT"], df.at[i, "MODELO"] = "valida", "55"
            df.at[i, "CNPJ_EMIT"], df.at[i, "UF_EMIT"] = k[6:20], UF_IBGE.get(k[:2], k[:2])
        elif k[7] in "12" and k[8] == "2" and cnpj_dv_ok(k[9:23]):
            df.at[i, "SIT"], df.at[i, "MODELO"] = "nfse", "NFS-e"
            df.at[i, "CNPJ_EMIT"], df.at[i, "UF_EMIT"] = k[9:23], UF_IBGE.get(k[:2], k[:2])
        elif dv_ok(k):
            df.at[i, "SIT"], df.at[i, "MODELO"] = "outro", k[20:22]
            df.at[i, "CNPJ_EMIT"], df.at[i, "UF_EMIT"] = k[6:20], UF_IBGE.get(k[:2], k[:2])
        else:
            df.at[i, "SIT"] = "dv"

    # Mesma nota em mais de uma NL (documentos NL distintos)
    nl_chv = df[(df["TIPO"] == "NL") & (df["SIT"].isin(["valida", "nfse"]))].drop_duplicates(subset=["CHAVE", "COUG", "NUDOC"])
    cont = nl_chv.groupby("CHAVE").size()
    df["N_NL"] = df["CHAVE"].map(cont).fillna(0).astype(int)
    df["REPETIDA"] = df["N_NL"] > 1

    # Emitente x credor, no nível da NF-e: na NL o credor costuma ser a UG pagadora (ex.: 130101-00001);
    # o fornecedor aparece como credor na PP/OP/OB. Só diverge quando NENHUM documento da nota tem
    # credor (CNPJ) com a mesma raiz do emitente.
    cred = df["COCREDOR"].fillna("").str.strip()
    ok_sit = df["SIT"].isin(["valida", "nfse"])
    raiz_c = cred.where(cred.str.fullmatch(r"\d{14}")).str[:8]
    raiz_e = df["CNPJ_EMIT"].str[:8]
    tem_c = raiz_c.notna() & ok_sit
    casa = (raiz_c == raiz_e) & tem_c
    df["CREDOR_DIF"] = ok_sit & tem_c.groupby(df["CHAVE"]).transform("any") & ~casa.groupby(df["CHAVE"]).transform("any")

    # Nome do emitente: cadastro de credores (CNPJ exato; se não houver, outro estabelecimento do mesmo CNPJ raiz)
    nomes = credor.dropna(subset=["NOCREDOR"]).drop_duplicates("COCREDOR").set_index("COCREDOR")["NOCREDOR"].str.strip()
    cnpjs = nomes[nomes.index.str.fullmatch(r"\d{14}")]
    por_raiz = cnpjs.groupby(cnpjs.index.str[:8]).first()
    df["EMIT"] = df["CNPJ_EMIT"].map(cnpjs)
    raiz = df["CNPJ_EMIT"].str[:8].map(por_raiz)
    df["EMIT_APROX"] = df["EMIT"].isna() & raiz.notna() & (df["CNPJ_EMIT"] != "")
    df["EMIT"] = df["EMIT"].fillna(raiz)

    df["CREDOR"] = (cred.where(cred != "", "") + " - " + df["NOCREDOR"].fillna("").str.strip()).str.strip(" -")
    df["VALOR"] = pd.to_numeric(df["VALOR"], errors="coerce")
    df["GC"] = df["COGESTAO"].astype(int).astype(str).str.zfill(5)
    df["GESTAO"] = df["GC"] + " · " + df["NOGESTAO"].fillna("Sem nome").str.strip()
    df["UG"] = df["COUG"].astype(str) + " · " + df["NOUG"].fillna("Sem nome").str.strip()
    ex = df["NUDOC"].str[:4]
    df["EX"] = ex.where(ex.str.fullmatch(r"\d{4}"), "")

    print(f"[{datetime.now():%H:%M:%S}] {len(df):,} vínculos nota × documento.")
    return df


# ── LGPD: anonimização de dados pessoais ────────────────────────────────────────
# CPF (credor com código de 11 dígitos ou emitente "000"+CPF) -> ***.123.456-**
# Pessoa física / empresário individual / MEI (nome sem termo empresarial) -> só iniciais,
# CNPJ com a raiz oculta e chave de acesso com o CNPJ do emitente oculto.
TERMOS_EMPRESA = re.compile(
    r"\b(LTDA|S/?A|SA|EIRELI|ME|EPP|MEI|CIA|COMERCIO|COMÉRCIO|SERVICO|SERVIÇO|SERVICOS|SERVIÇOS|INDUSTRIA|INDÚSTRIA|"
    r"DISTRIBUIDORA|DISTRI|ASSOCIACAO|ASSOCIAÇÃO|FUNDACAO|FUNDAÇÃO|INSTITUTO|COOPERATIVA|SOLUCOES|SOLUÇÕES|SISTEMAS|"
    r"TECNOLOGIA|CONSTRUTORA|EMPRESA|SOCIEDADE|GRUPO|BRASIL|DISTRITO|SECRETARIA|FUNDO|BANCO|MEDICA|MÉDICA|CLINICA|CLÍNICA|"
    r"HOSPITAL|FARMACIA|FARMÁCIA|LABORATORIO|LABORATÓRIO|EQUIPAMENTOS|MATERIAIS|PRODUTOS|REPRESENTACOES|REPRESENTAÇÕES|"
    r"ENGENHARIA|CONSULTORIA|TRANSPORTES|LOCADORA|LOCACAO|LOCAÇÃO|AUTO|PECAS|PEÇAS|ALIMENTOS|CONFECCOES|CONFECÇÕES|GRAFICA|"
    r"GRÁFICA|EDITORA|ESCOLA|COLEGIO|COLÉGIO|CENTRO|ASSESSORIA|ADMINISTRACAO|ADMINISTRAÇÃO|PARTICIPACOES|PARTICIPAÇÕES|"
    r"HOLDING|TELECOM|ENERGIA|SEGURANCA|SEGURANÇA|VIGILANCIA|VIGILÂNCIA|LIMPEZA|MANUTENCAO|MANUTENÇÃO|INFORMATICA|"
    r"INFORMÁTICA|COMUNICACAO|COMUNICAÇÃO|PUBLICIDADE|ODONTO|ODONTOLOGIA|OTICA|ÓTICA|PAPELARIA|SUPERMERCADO|MERCADO|"
    r"MERCADINHO|PADARIA|RESTAURANTE|HOTEL|LANCHONETE|AGRO|AGROPECUARIA|AGROPECUÁRIA|VETERINARIA|VETERINÁRIA|AMBIENTAL|"
    r"TERCEIRIZACAO|TERCEIRIZAÇÃO|DIAGNOSTICO|DIAGNÓSTICO|IMAGEM|SAUDE|SAÚDE|CIENTIFICA|CIENTÍFICA|IMPORT|EXPORT|TRADING|"
    r"LOGISTICA|LOGÍSTICA|EVENTOS|PROMOCAO|PROMOÇÃO|PROMOCOES|PROMOÇÕES|MOVEIS|MÓVEIS|VEICULOS|VEÍCULOS|MOTORS|"
    r"COMBUSTIVEIS|COMBUSTÍVEIS|POSTO|GAS|GÁS|AGUA|ÁGUA|TURISMO|VIAGENS|SOFTWARE|DIGITAL|ONLINE|NET|TELEFONIA|OPERADORA|"
    r"PLANO|SEGUROS|CORRETORA|CONTABILIDADE|ADVOCACIA|ADVOGADOS|ARQUITETURA|DESIGN|STUDIO|ESTUDIO|ESTÚDIO|PRODUCOES|"
    r"PRODUÇÕES|FILMES|MUSICA|MÚSICA|ARTES|CULTURAL|ESPORTE|ESPORTES|ACADEMIA|FITNESS|CONSORCIO|CONSÓRCIO|FERRAGENS|"
    r"FERRAMENTAS|JORNADA|LIDER|LÍDER|METRO|METRÔ|GPAP|VIACAO|VIAÇÃO|EXPRESSO|TRANSPORTE|TERMINAL|TECNICA|TÉCNICA|"
    r"COMPANHIA|CAIXA|CONFEDERACAO|CONFEDERAÇÃO|SINDICATO|ORGANIZACAO|ORGANIZAÇÃO|PREFEITURA|MUNICIPIO|MUNICÍPIO|"
    r"UNIVERSIDADE|FACULDADE|TRIBUNAL|CAMARA|CÂMARA|MINISTERIO|MINISTÉRIO|DEPARTAMENTO|AUTARQUIA|AGENCIA|AGÊNCIA)\b"
)
PARTICULAS = {"DE", "DA", "DO", "DAS", "DOS", "E"}
RE_CPF11 = re.compile(r"(?<!\d)\d{11}(?!\d)")


def cnpj_dv_ok(c: str) -> bool:
    if not re.fullmatch(r"[0-9A-Z]{12}\d{2}", c) or len(set(c)) == 1:  # CNPJ alfanumérico: DVs numéricos
        return False
    def dv(base):
        pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2][-len(base):] if len(base) == 12 else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        r = sum((ord(d) - 48) * p for d, p in zip(base, pesos)) % 11
        return "0" if r < 2 else str(11 - r)
    d1 = dv(c[:12])
    return c[12] == d1 and c[13] == dv(c[:12] + d1)


def parece_pf(nome) -> bool:
    if not isinstance(nome, str) or not nome.strip():
        return False
    n = nome.strip().upper()
    if RE_CPF11.search(n):
        return True
    if re.search(r"\d", n):
        return False
    if TERMOS_EMPRESA.search(n):
        return False
    pal = n.split()
    return 2 <= len(pal) <= 6 and all(re.fullmatch(r"[A-ZÀ-Ü'\.-]+", p) for p in pal)


def iniciais(nome) -> str:
    nome = RE_CPF11.sub("", str(nome or "")).strip()
    return " ".join(p[0] + "." for p in nome.split() if p.upper() not in PARTICULAS)


def mascara_cpf(c11: str) -> str:
    return f"***.{c11[3:6]}.{c11[6:9]}-**"


def mascara_cnpj(c14: str) -> str:
    return f"**.***.***/{c14[8:12]}-{c14[12:14]}"


def fmt_cnpj(c14: str) -> str:
    return f"{c14[:2]}.{c14[2:5]}.{c14[5:8]}/{c14[8:12]}-{c14[12:14]}"


def anonimizar(df: pd.DataFrame, ugn: dict):
    """Devolve (CHAVE_PUB, CREDOR_PUB, EM, emitentes) já sem dados pessoais."""
    # Emitentes distintos
    emit, eid, protegido = {}, {}, {}
    for c, nome, aprox in df[df["CNPJ_EMIT"] != ""][["CNPJ_EMIT", "EMIT", "EMIT_APROX"]].drop_duplicates("CNPJ_EMIT").itertuples(index=False):
        nome = nome if isinstance(nome, str) else ""
        if c.startswith("000") and not cnpj_dv_ok(c):  # CPF no campo do CNPJ
            ident, nm, prot = mascara_cpf(c[3:]), iniciais(nome), True
        elif parece_pf(nome):
            ident, nm, prot = mascara_cnpj(c), iniciais(nome), True
        else:
            ident, nm, prot = fmt_cnpj(c), nome, False
        eid[c] = len(emit)
        emit[len(emit)] = {"i": ident, "n": nm, "a": bool(aprox)}
        protegido[c] = prot

    def chave_pub(chave, sit, cnpj):
        if sit == "nfse" and cnpj and protegido.get(cnpj):
            return chave[:9] + "*" * 14 + chave[23:]  # CNPJ do emitente na chave de NFS-e
        if sit == "dv" or (cnpj and protegido.get(cnpj)):
            return chave[:6] + "*" * 14 + chave[20:]  # oculta o CNPJ/CPF do emitente dentro da chave
        return chave

    chaves = [chave_pub(k, s_, c) for k, s_, c in zip(df["CHAVE"], df["SIT"], df["CNPJ_EMIT"])]
    em = df["CNPJ_EMIT"].map(eid)

    def credor_pub(cod, nome):
        cod = (cod or "").strip()
        nome = (nome or "").strip() if isinstance(nome, str) else ""
        if re.fullmatch(r"\d{11}", cod):  # CPF
            return f"{mascara_cpf(cod)} - {iniciais(nome)}".strip(" -")
        if re.fullmatch(r"\d{14}", cod) and parece_pf(nome):  # MEI / empresário individual
            return f"{mascara_cnpj(cod)} - {iniciais(nome)}"
        if re.fullmatch(r"\d{6}-\d{5}", cod):  # UG pagadora (ex.: 130101-00001)
            return f"{cod} · {ugn.get(cod[:6], '')}".strip(" ·")
        nome = RE_CPF11.sub("", nome).strip()
        return f"{cod} - {nome}".strip(" -")

    credores = [credor_pub(c, n) for c, n in zip(df["COCREDOR"].fillna(""), df["NOCREDOR"])]
    return chaves, credores, em, emit


def gerar_html(df: pd.DataFrame) -> str:
    ugn = dict(zip(df["COUG"].astype(str), df["NOUG"].fillna("").str.strip()))
    chaves, credores, em, emit = anonimizar(df, ugn)
    out = pd.DataFrame({
        "COUG": df["COUG"].astype(str),
        "GC": df["GC"],
        "DOC": df["NUDOC"],
        "TIPO": df["TIPO"],
        "DATA": df["DATA"].dt.strftime("%d/%m/%Y").fillna(""),
        "MES": df["DATA"].dt.month.fillna(0).astype(int),
        "EX": df["EX"],
        "CREDOR": credores,
        "CHAVE": chaves,
        "EM": em.astype(object).where(em.notna(), None),
        "UF_EMIT": df["UF_EMIT"],
        "MODELO": df["MODELO"],
        "VALOR": df["VALOR"].round(2),
        "SIT": df["SIT"],
        "N_NL": df["N_NL"],
        "REPETIDA": df["REPETIDA"],
        "CREDOR_DIF": df["CREDOR_DIF"],
        "CANCELADO": df["CANCELADO"].fillna(0).astype(int) == 1,
    })
    out = out.astype(object).where(out.notna(), None)
    dados = {
        "rows": out.to_dict(orient="records"),
        "ug": dict(zip(df["COUG"].astype(str), df["UG"])),
        "gestao": dict(zip(df["GC"], df["GESTAO"])),
        "emit": {str(k): v for k, v in emit.items()},
    }
    return (HTML_TEMPLATE
            .replace("__DADOS__", json.dumps(dados, ensure_ascii=False))
            .replace("__TIMESTAMP__", datetime.now().strftime("%d/%m/%Y %H:%M:%S")))


def main() -> None:
    parser = argparse.ArgumentParser(description="NF-e Vinculadas — gera HTML local (não publica no GitHub).")
    parser.add_argument("--out", type=str, default=ARQUIVO_HTML, help="Arquivo HTML de saída")
    args = parser.parse_args()

    try:
        df = extrair()
    except oracledb.DatabaseError as e:
        print(f"\nErro de banco de dados: {e}", file=sys.stderr)
        sys.exit(1)

    Path(args.out).write_text(gerar_html(df), encoding="utf-8")
    print(f"[{datetime.now():%H:%M:%S}] HTML salvo (local): {args.out}")

    docs = df.drop_duplicates(subset=["COUG", "COGESTAO", "NUDOC"])
    print("\n-- Resumo ----------------------------------------------------------")
    print(f"  Vínculos nota x documento : {len(df):,}")
    print(f"  NF-e válidas distintas    : {df.loc[df['SIT'] == 'valida', 'CHAVE'].nunique():,}")
    print(f"  Identificador curto (9)   : {(df['SIT'] == 'curta').sum():,}")
    print(f"  NFS-e (chave truncada)    : {(df['SIT'] == 'nfse').sum():,}")
    print(f"  Dígito verificador inválido: {(df['SIT'] == 'dv').sum():,}")
    print(f"  Chave inválida (outras)   : {(df['SIT'] == 'invalida').sum():,}")
    print(f"  Outro modelo              : {(df['SIT'] == 'outro').sum():,}")
    print(f"  Notas em >1 NL            : {df.loc[df['REPETIDA'], 'CHAVE'].nunique():,}")
    print(f"  Emitente != credor        : {int(df['CREDOR_DIF'].sum()):,}")
    print(f"  Docs cancelados c/ nota   : {df.loc[df['CANCELADO'] == 1, ['COUG', 'NUDOC']].drop_duplicates().shape[0]:,}")
    print(f"  Documentos distintos      : {len(docs):,}  (sem valor: {int(docs['VALOR'].isna().sum()):,})")
    print("-------------------------------------------------------------------\n")


if __name__ == "__main__":
    main()
