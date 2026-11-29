"""Start/resume route guards the snapshot and backfills the first prepared roll."""
import time
from unittest.mock import MagicMock, patch
from flask import Blueprint, Flask
from app.blueprints.production.orders import register_production_order_routes


def start_client(counter_data):
    app = Flask(__name__)
    app.secret_key = 'unit-test'
    bp = Blueprint('production',__name__)
    register_production_order_routes(bp,lambda: '/')
    app.register_blueprint(bp)
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(zalogowany=True,rola='masteradmin',login='tester',grupa='ALL')
    conn = MagicMock()
    cur = conn.cursor.return_value
    current_sql = ['']
    def execute(sql,args=None):
        current_sql[0] = sql
    cur.execute.side_effect = execute
    def fetch():
        sql = current_sql[0]
        if 'SELECT produkt, tonaz, sekcja' in sql:
            return ('Milk',1000,'Workowanie','2026-11-28','WORKI_ZGRZEWANE_20','zawieszone',0,65,3,'LOT','worki')
        if 'SELECT start_machine_counter' in sql: return (0,)
        if 'SELECT MAX(licznik_stop)' in sql: return (None,)
        if 'SELECT COUNT' in sql: return (0,)
        if 'SELECT id, opakowanie_id' in sql: return (10,65)
        return None
    cur.fetchone.side_effect = fetch
    return client,conn,cur


def run_resume(data):
    client,conn,cur = start_client(data)
    with patch('app.blueprints.production.orders.get_db_connection',return_value=conn), patch(
            'app.blueprints.production.orders.get_table_name',return_value='plan_produkcji_agro'), patch(
            'app.blueprints.production.orders.get_latest_data',return_value=data), patch(
            'app.services.planning.start_guard.guard_section_start',return_value=None), patch(
            'app.services.workowanie_validation_service.WorkowanieValidationService.validate_start',return_value=(True,None)), patch(
            'app.blueprints.production.orders.audit_log'), patch(
            'app.blueprints.production.orders.log_plan_history'), patch('app.db.create_notifications'):
        response=client.post('/start_zlecenie/328',data={
            'linia':'AGRO','sekcja':'Workowanie','nr_partii':'LOT'})
    return response,conn,cur


def test_missing_telemetry_blocks_resume_before_updating_order_or_rolls():
    response,conn,cur=run_resume({'counter':0,'broker_connected':False,'last_update':0})
    assert response.status_code == 302
    assert not any("SET status='w toku'" in call.args[0] for call in cur.execute.call_args_list)
    conn.commit.assert_not_called()


def test_resume_prepared_first_roll_uses_original_zero_not_current_250():
    response,conn,cur=run_resume({'counter':250,'broker_connected':True,'last_update':time.time()})
    assert response.status_code == 302
    updates=[call.args[1] for call in cur.execute.call_args_list
             if call.args[0].startswith('UPDATE agro_plan_opakowania SET licznik_start')]
    assert updates == [(0,10)]
    conn.commit.assert_called_once()
