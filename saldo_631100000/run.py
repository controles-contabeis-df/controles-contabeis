import oracledb, pandas as pd
oracledb.init_oracle_client(lib_dir=r"C:\oracle\instantclient_23_0")
sql=open("saldo_631100000_por_ug.sql",encoding="utf-8").read()
con=oracledb.connect(user="usefp79",password="bo39ra",dsn="10.69.1.118:1521/oraprd06")
cur=con.cursor()
cur.execute("SELECT COCONTACONTABIL, NOCONTACONTABIL, INCONTACORRENTE FROM MIL2026.VCONTACONTABIL WHERE COCONTACONTABIL='631100000'")
print(cur.fetchall())
cur.execute(sql); cols=[c[0] for c in cur.description]
df=pd.DataFrame(cur.fetchall(),columns=cols)
print(len(df), df[["TOTAL_DEBITO","TOTAL_CREDITO","SALDO_ATUAL"]].sum().to_dict())
print(df.head(), (df.SALDO_ATUAL<0).sum())
df.to_pickle("df.pkl")
