from flask import Blueprint
from .backups import register_admin_backup_routes
from .bugs import register_admin_bug_routes
from .diagnostics import register_admin_diagnostics_routes
from .production import register_admin_production_routes
from .roles import register_admin_roles_routes
from .system import register_admin_system_routes
from .team import register_admin_team_routes
from .users_center import register_users_center_routes
from .email_center import register_email_center_routes
from .packaging_alerts import register_packaging_alert_routes
from .stock_alert_emails import register_stock_alert_email_routes
from .workowanie_times import register_admin_workowanie_times_routes
from .warehouse_capacities import register_admin_warehouse_capacities_routes
from .raw_materials import register_admin_raw_materials_routes
from .zasyp_etapy_times import register_admin_zasyp_etapy_times_routes
from .email_history import register_admin_email_history_routes
from .tank_settings import register_admin_tank_settings_routes
from .user_permissions import register_user_permissions_routes
from .process_flow import register_admin_process_flow_routes
from .tsc_labels import register_tsc_label_routes
from app.db import create_notification_for_login, list_online_users
from app.core.hall_roles import with_hall_roles

def _load_roles(cursor):
    try:
        cursor.execute("SELECT name, label FROM roles ORDER BY id ASC")
        return with_hall_roles(cursor.fetchall())
    except Exception:
        return with_hall_roles([('admin', 'admin'), ('planista', 'planista'), ('pracownik', 'pracownik'), ('magazynier', 'magazynier'), ('dur', 'dur'), ('zarzad', 'zarzad'), ('laborant', 'laborant')])

admin_bp = Blueprint('admin', __name__)
register_admin_backup_routes(admin_bp)
register_admin_bug_routes(admin_bp, create_notification=create_notification_for_login)
register_admin_diagnostics_routes(admin_bp)
register_admin_production_routes(admin_bp, load_roles=_load_roles)
register_admin_roles_routes(admin_bp)
register_admin_system_routes(admin_bp, list_online_users=list_online_users)
register_admin_team_routes(admin_bp, load_roles=_load_roles)
register_admin_workowanie_times_routes(admin_bp)
register_admin_warehouse_capacities_routes(admin_bp)
register_admin_raw_materials_routes(admin_bp)
register_admin_zasyp_etapy_times_routes(admin_bp)
register_admin_email_history_routes(admin_bp)
register_admin_tank_settings_routes(admin_bp)
register_user_permissions_routes(admin_bp)
register_admin_process_flow_routes(admin_bp)
register_tsc_label_routes(admin_bp)

register_users_center_routes(admin_bp)

register_packaging_alert_routes(admin_bp)
register_stock_alert_email_routes(admin_bp)
register_email_center_routes(admin_bp)
