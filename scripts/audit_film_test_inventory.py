"""Read-only film reconciliation report for biblioteka_testowa on port 3307."""
import argparse
import json
from pathlib import Path
from dotenv import dotenv_values
import mysql.connector


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    env = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
    conn = mysql.connector.connect(host=env['DB_HOST'],port=3307,user=env['DB_USER'],
        password=env['DB_PASSWORD'],database='biblioteka_testowa',use_pure=True,buffered=True)
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('START TRANSACTION READ ONLY')
        cur.execute('SELECT DATABASE() AS db')
        assert cur.fetchone()['db'] == 'biblioteka_testowa'
        queries = {
            'orphan_order_links': "SELECT ap.id,ap.plan_id,ap.opakowanie_id,ap.stan_poczatkowy,ap.stan_koncowy,ap.is_active FROM agro_plan_opakowania ap LEFT JOIN magazyn_opakowania o ON o.id=ap.opakowanie_id WHERE o.id IS NULL ORDER BY ap.id",
            'invalid_roll_balances': "SELECT id,plan_id,opakowanie_id,stan_poczatkowy,stan_koncowy FROM agro_plan_opakowania WHERE stan_poczatkowy<0 OR stan_koncowy<0 OR stan_koncowy>stan_poczatkowy ORDER BY id",
            'nested_stock_overflow': "SELECT o.id,o.nr_palety,o.stan_magazynowy,SUM(r.ilosc_szt) AS registered_rolls FROM magazyn_opakowania o JOIN magazyn_opakowania_rolki r ON r.parent_opakowanie_id=o.id AND r.status='NA_PALECIE' GROUP BY o.id,o.nr_palety,o.stan_magazynowy HAVING SUM(r.ilosc_szt)>o.stan_magazynowy",
            'lp01_items': "SELECT o.id,o.nr_palety,o.nazwa,o.stan_magazynowy,o.nr_partii,(SELECT MAX(ap.plan_id) FROM agro_plan_opakowania ap WHERE ap.opakowanie_id=o.id AND ap.is_active=TRUE) AS active_plan FROM magazyn_opakowania o WHERE UPPER(o.lokalizacja) IN ('LP01','MASZYNA') AND o.stan_magazynowy>0 ORDER BY o.id",
            'closed_rolls_stock_mismatch': "SELECT ap.id AS link_id,ap.plan_id,o.id AS packaging_id,o.nr_palety,o.stan_magazynowy,ap.stan_koncowy FROM agro_plan_opakowania ap JOIN magazyn_opakowania o ON o.id=ap.opakowanie_id WHERE ap.is_active=FALSE AND ap.stan_koncowy IS NOT NULL AND UPPER(o.lokalizacja) IN ('LP01','MASZYNA') AND ABS(o.stan_magazynowy-ap.stan_koncowy)>0.001 AND NOT EXISTS(SELECT 1 FROM agro_plan_opakowania later WHERE later.opakowanie_id=ap.opakowanie_id AND later.id>ap.id) ORDER BY ap.id",
        }
        result = {'database':'biblioteka_testowa','port':3307,'read_only':True,
            'instruction':'Rozbieżności są kandydatami do weryfikacji historii i stanu fizycznego. Raport nie koryguje ilości ani nie usuwa powiązań.'}
        for name, sql in queries.items():
            cur.execute(sql)
            result[name] = cur.fetchall()
        output = Path(args.output)
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
        print(json.dumps({name:len(result[name]) for name in queries},ensure_ascii=False))
        print(str(output.resolve()))
    finally:
        conn.rollback()
        conn.close()


if __name__ == '__main__':
    main()
