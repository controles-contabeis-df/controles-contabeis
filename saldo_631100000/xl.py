import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
df=pd.read_pickle("df.pkl")
wb=Workbook(); ws=wb.active; ws.title="Saldo por UG"
ws.append(["Conta 631100000 - RP NÃO PROCESSADOS A LIQUIDAR - Saldo atual por Unidade Gestora (MIL2026, extraído em 29/12/2026)"])
ws["A1"].font=Font(bold=True,size=12)
ws.append([])
h=["Cód. UG","Unidade Gestora","Débito","Crédito","Saldo (Crédito − Débito)"]
ws.append(h)
for c in ws[3]:
    c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="1F4E78"); c.alignment=Alignment(horizontal="center")
for r in df.itertuples(index=False):
    ws.append([str(r.COD_UG),(r.NOME_UG or "").strip(),float(r.TOTAL_DEBITO),float(r.TOTAL_CREDITO),float(r.SALDO_ATUAL)])
n=ws.max_row
ws.append(["","TOTAL",f"=SUM(C4:C{n})",f"=SUM(D4:D{n})",f"=SUM(E4:E{n})"])
for c in ws[ws.max_row]: c.font=Font(bold=True)
for row in ws.iter_rows(min_row=4,min_col=3,max_col=5):
    for c in row: c.number_format='#,##0.00'
for col,w in zip("ABCDE",[10,60,20,20,24]): ws.column_dimensions[col].width=w
wb.save("Saldo_631100000_por_UG.xlsx")
print(df.assign(N=df.NOME_UG.str.strip())[["COD_UG","N","SALDO_ATUAL"]])
